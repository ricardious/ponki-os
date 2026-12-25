"""Telegram for one private chat: notifications (ADR-0014), bot (ADR-0015) and safe HTML (ADR-0026).

Untrusted data (Moodle, transcripts, agent output) is always escaped before wrapping in Telegram
HTML tags, and link previews stay disabled so external text can never inject markup or links.
The bot token is part of the request URL, so it never appears in errors or logs from here.
"""

import json
import logging
import re
import stat
from dataclasses import dataclass
from html import escape as html_escape
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from ponki_worker.errors import ConfigurationError, PonkiError

API = "https://api.telegram.org"
MAX_CHARS = 4000  # Telegram's limit is 4096
TOKEN_FILE = "telegram.token"  # noqa: S105 - a file name, not a secret
CHAT_FILE = "telegram.json"

# httpx logs request URLs at INFO; the URL carries the token.
logging.getLogger("httpx").setLevel(logging.WARNING)

_SECTION_TAIL = re.compile(r"(?:\s*-\s*|\s+)secci[oó]n\s+\S+\s*$", re.IGNORECASE)
_CLASS_PREFIX = re.compile(r"^clase\s+magistral\s+", re.IGNORECASE)
_CODE_PREFIX = re.compile(r"^\d{3,5}\s*(?:-\s*)?(?=[A-Za-zÁÉÍÓÚÜÑáéíóúüñ])")
_ROMAN = frozenset({"I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X"})
_LOWER_WORDS = frozenset(
    {
        "a",
        "al",
        "con",
        "de",
        "del",
        "e",
        "el",
        "en",
        "la",
        "las",
        "los",
        "o",
        "para",
        "por",
        "sin",
        "u",
        "y",
    }
)

_HTML_TAG = re.compile(r"<(/?)(b|i|code|pre|blockquote)>")
_FENCED_BLOCK = re.compile(r"```[A-Za-z0-9_+-]*\n?(.*?)```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
# Whatever Telegram would turn into a tappable link. A model that read a hostile text could be
# talked into linking to a phishing page, or to one that carries the owner's data in its URL.
_MD_LINK = re.compile(r"\[([^\]\n]{1,300})\]\(\s*([^)\s]+)[^)\n]*\)")
_LINK = re.compile(
    r"(?:\b[a-z][a-z0-9+.-]{1,20}://|\bwww\.)[^\s<>«»\x00]+"
    r"|\b(?:[\w-]+\.)+[a-z]{2,24}/[^\s<>«»\x00]+"
    r"|\b(?:[\w-]+\.)+(?:com|org|net|edu|gob|gt|io|me|app|dev|co|info|xyz|ly|site|top|link|click"
    r"|online|shop|live|ru|cn|es|mx)\b",
    re.IGNORECASE,
)
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.MULTILINE)
_BULLET = re.compile(r"^([ \t]*)[-*]\s+", re.MULTILINE)
_BOLD_STAR = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
_BOLD_UNDER = re.compile(r"__(?=\S)(.+?)(?<=\S)__")
_ITALIC_STAR = re.compile(r"(?<!\*)\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)")


class TelegramError(PonkiError):
    """Telegram could not be reached or refused the message."""


class TelegramConfig(BaseModel):
    token: SecretStr
    chat_id: int


@dataclass(frozen=True, slots=True)
class Fmt:
    """Safe renderer for Telegram HTML (html=True) or clean plain text (html=False)."""

    html: bool = False

    def esc(self, text: object) -> str:
        raw = str(text)
        return html_escape(raw, quote=False) if self.html else raw

    def b(self, text: object) -> str:
        escaped = self.esc(text)
        return f"<b>{escaped}</b>" if self.html else escaped

    def i(self, text: object) -> str:
        escaped = self.esc(text)
        return f"<i>{escaped}</i>" if self.html else escaped

    def code(self, text: object) -> str:
        escaped = self.esc(text)
        return f"<code>{escaped}</code>" if self.html else escaped

    def quote(self, text: object) -> str:
        escaped = self.esc(text)
        return f"<blockquote>{escaped}</blockquote>" if self.html else escaped


def clean_course_name(name: str) -> str:
    """Make verbose Moodle/Meet course titles concise and readable on a phone screen."""
    cleaned = " ".join(name.split())
    cleaned = _CLASS_PREFIX.sub("", cleaned).strip()
    cleaned = _SECTION_TAIL.sub("", cleaned).strip(" -")
    cleaned = _CODE_PREFIX.sub("", cleaned).strip()
    if not cleaned:
        return " ".join(name.split())
    letters = [ch for ch in cleaned if ch.isalpha()]
    # Keep short acronyms like "SO2", "IPC1", "BD1" uppercase; soften ALL-CAPS course titles.
    if letters and all(ch.isupper() for ch in letters) and (" " in cleaned or len(cleaned) > 5):
        words = cleaned.split(" ")
        titled: list[str] = []
        for idx, word in enumerate(words):
            if word in _ROMAN or (len(word) <= 4 and any(ch.isdigit() for ch in word)):
                titled.append(word)
            elif idx > 0 and word.casefold() in _LOWER_WORDS:
                titled.append(word.casefold())
            else:
                titled.append(word.capitalize())
        return " ".join(titled)
    return cleaned


def human_bytes(size: int) -> str:
    """Readable file size: 5 B, 13.9 KB, 2.4 MB."""
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB", "GB"):
        value /= 1024.0
        if value < 1024.0 or unit == "GB":
            return f"{value:.1f} {unit}"
    return f"{size} B"


def format_ai_reply(text: str, *, html: bool = False) -> str:
    """Render an AI reply safely: escape first, then convert simple Markdown to clean HTML/text."""
    source = html_escape(text, quote=False) if html else text
    placeholders: list[str] = []

    def stash(rendered: str) -> str:
        token = f"\x00PH{len(placeholders)}\x00"
        placeholders.append(rendered)
        return token

    def replace_fenced(match: re.Match[str]) -> str:
        body = match.group(1).strip("\n")
        return stash(f"<pre>{body}</pre>" if html else body)

    def replace_inline(match: re.Match[str]) -> str:
        body = match.group(1)
        return stash(f"<code>{body}</code>" if html else body)

    def replace_link(match: re.Match[str]) -> str:
        link = match.group(0).rstrip(".,;:!?)*_")
        if html_escape("&") in match.group(0)[len(link) - 4 :]:  # do not cut an entity
            link = match.group(0)
        return stash(f"<code>{link}</code>") + match.group(0)[len(link) :]

    work = _FENCED_BLOCK.sub(replace_fenced, source)
    work = _INLINE_CODE.sub(replace_inline, work)
    if html:
        work = _MD_LINK.sub(r"\1 (\2)", work)
        work = _LINK.sub(replace_link, work)
    work = _HEADING.sub(lambda m: f"<b>{m.group(1)}</b>" if html else m.group(1), work)
    work = _BULLET.sub(r"\1• ", work)
    work = _BOLD_STAR.sub(lambda m: f"<b>{m.group(1)}</b>" if html else m.group(1), work)
    work = _BOLD_UNDER.sub(lambda m: f"<b>{m.group(1)}</b>" if html else m.group(1), work)
    work = _ITALIC_STAR.sub(lambda m: f"<i>{m.group(1)}</i>" if html else m.group(1), work)

    for index, rendered in enumerate(placeholders):
        work = work.replace(f"\x00PH{index}\x00", rendered)
    return work


def _read_private(path: Path) -> str:
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ConfigurationError(f"{path} must be private: chmod 600 {path}")
    return path.read_text(encoding="utf-8").strip()


def load_config(config_dir: Path) -> TelegramConfig | None:
    """None when Telegram is not configured on this PC."""
    token_path, chat_path = config_dir / TOKEN_FILE, config_dir / CHAT_FILE
    if not token_path.exists() or not chat_path.exists():
        return None
    try:
        token = _read_private(token_path)
        chat = json.loads(_read_private(chat_path))
        return TelegramConfig(token=SecretStr(token), chat_id=chat["chat_id"])
    except (OSError, ValueError, KeyError, TypeError, ValidationError):
        raise ConfigurationError(f"Telegram configuration in {config_dir} is unreadable") from None


def split(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Chunks of at most ``limit`` characters, cut at line breaks when possible."""
    chunks: list[str] = []
    current = ""
    for line in text.splitlines():
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            candidate = line
        current = candidate
    if current.strip():
        chunks.append(current)
    return chunks


def _update_open_tags(segment: str, open_tags: list[str]) -> list[str]:
    tags = list(open_tags)
    for match in _HTML_TAG.finditer(segment):
        closing, name = bool(match.group(1)), match.group(2)
        if not closing:
            tags.append(name)
        elif name in tags:
            idx = len(tags) - 1 - tags[::-1].index(name)
            tags.pop(idx)
    return tags


def _close_tags(tags: list[str]) -> str:
    return "".join(f"</{tag}>" for tag in reversed(tags))


def _open_tags(tags: list[str]) -> str:
    return "".join(f"<{tag}>" for tag in tags)


def _safe_cut(text: str, max_len: int) -> int:
    """Find a cut index <= max_len that does not split an HTML tag or entity."""
    if len(text) <= max_len:
        return len(text)
    cut = max_len
    lt = text.rfind("<", 0, cut)
    gt = text.rfind(">", 0, cut)
    if lt > gt:
        cut = lt
    amp = text.rfind("&", 0, cut)
    semi = text.rfind(";", 0, cut)
    if amp > semi and cut - amp <= 8:
        cut = amp
    return cut if cut > 0 else max_len


def split_html(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Split Telegram HTML into balanced chunks of at most ``limit`` characters."""
    chunks: list[str] = []
    current = ""
    active: list[str] = []

    def flush() -> None:
        nonlocal current
        if current.strip():
            chunks.append(current + _close_tags(active))
        current = _open_tags(active)

    for line in text.splitlines():
        pending = line
        while True:
            closing_len = len(_close_tags(active))
            prefix = f"{current}\n" if current and current != _open_tags(active) else current
            candidate = f"{prefix}{pending}"
            next_tags = _update_open_tags(pending, active)
            if len(candidate) + len(_close_tags(next_tags)) <= limit:
                current = candidate
                active = next_tags
                break
            if current and current != _open_tags(active):
                flush()
                continue
            # Single line exceeds limit: split safely outside tags/entities.
            overhead = len(current) + closing_len + 16  # room to close newly opened tags
            budget = max(1, limit - overhead)
            cut = _safe_cut(pending, budget)
            piece = pending[:cut]
            active = _update_open_tags(piece, active)
            current = f"{current}{piece}"
            flush()
            pending = pending[cut:]
            if not pending:
                break

    if current.strip() and current != _open_tags(active):
        chunks.append(current + _close_tags(active))
    return chunks


class TelegramSender:
    def __init__(
        self, config: TelegramConfig, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._config = config
        self._transport = transport

    @property
    def chat_id(self) -> int:
        return self._config.chat_id

    async def _call(self, method: str, payload: dict[str, Any], *, wait: float = 0) -> Any:
        url = f"{API}/bot{self._config.token.get_secret_value()}/{method}"
        async with httpx.AsyncClient(
            transport=self._transport, timeout=20.0 + wait, follow_redirects=False
        ) as client:
            try:
                response = await client.post(url, json=payload)
                body = response.json()
            except httpx.HTTPError as exc:
                raise TelegramError(f"Telegram unreachable: {type(exc).__name__}") from None
            except ValueError:
                raise TelegramError(f"Telegram answered {response.status_code}") from None
        if not isinstance(body, dict) or body.get("ok") is not True:
            detail = body.get("description") if isinstance(body, dict) else None
            raise TelegramError(f"Telegram refused {method}: {detail or 'unknown'}")
        return body.get("result")

    async def send(
        self,
        text: str,
        *,
        silent: bool = False,
        html: bool = False,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        chunks = split_html(text) if html else split(text)
        for index, chunk in enumerate(chunks):
            payload: dict[str, Any] = {
                "chat_id": self._config.chat_id,
                "text": chunk,
                "link_preview_options": {"is_disabled": True},
                "disable_notification": silent,
            }
            if html:
                payload["parse_mode"] = "HTML"
            if reply_markup is not None and index == len(chunks) - 1:
                payload["reply_markup"] = reply_markup
            await self._call("sendMessage", payload)

    async def answer_callback_query(
        self, callback_query_id: str, *, text: str | None = None
    ) -> None:
        payload: dict[str, Any] = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text[:200]
        await self._call("answerCallbackQuery", payload)

    async def download_document(self, file_id: str, limit: int) -> bytes:
        """Only fetch Telegram-hosted file paths, without forwarding redirects or secrets."""
        meta = await self._call("getFile", {"file_id": file_id})
        path = meta.get("file_path") if isinstance(meta, dict) else None
        if not isinstance(path, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", path):
            raise TelegramError("Ruta de archivo inválida.")
        url = f"{API}/file/bot{self._config.token.get_secret_value()}/{path}"
        data = bytearray()
        try:
            async with (
                httpx.AsyncClient(transport=self._transport, timeout=20) as client,
                client.stream("GET", url) as response,
            ):
                response.raise_for_status()
                async for chunk in response.aiter_bytes():
                    if len(data) + len(chunk) > limit:
                        raise TelegramError("Archivo demasiado grande.")
                    data.extend(chunk)
        except httpx.HTTPError:
            raise TelegramError("No pude descargar el archivo.") from None
        return bytes(data)

    async def send_document(
        self,
        filename: str,
        data: bytes,
        *,
        caption: str | None = None,
        mime_type: str = "application/octet-stream",
    ) -> None:
        url = f"{API}/bot{self._config.token.get_secret_value()}/sendDocument"
        form: dict[str, str] = {"chat_id": str(self._config.chat_id)}
        if caption:
            form["caption"] = caption[:1000]
        async with httpx.AsyncClient(
            transport=self._transport, timeout=30.0, follow_redirects=False
        ) as client:
            try:
                response = await client.post(
                    url,
                    data=form,
                    files={"document": (filename, data, mime_type)},
                )
                body = response.json()
            except httpx.HTTPError as exc:
                raise TelegramError(f"Telegram unreachable: {type(exc).__name__}") from None
            except ValueError:
                raise TelegramError(f"Telegram answered {response.status_code}") from None
        if not isinstance(body, dict) or body.get("ok") is not True:
            detail = body.get("description") if isinstance(body, dict) else None
            raise TelegramError(f"Telegram refused sendDocument: {detail or 'unknown'}")

    async def set_commands(self, commands: dict[str, str]) -> None:
        """Suggestions shown when typing "/", only in the owner's chat."""
        payload = {
            "commands": [{"command": k, "description": v} for k, v in commands.items()],
            "scope": {"type": "chat", "chat_id": self._config.chat_id},
        }
        await self._call("setMyCommands", payload)

    async def typing(self) -> None:
        await self._call("sendChatAction", {"chat_id": self._config.chat_id, "action": "typing"})

    async def updates(
        self, offset: int | None, *, wait: int = 50, include_callbacks: bool = False
    ) -> list[dict[str, Any]]:
        """Long polling. Edits, channels and the rest are never requested."""
        allowed = ["message", "callback_query"] if include_callbacks else ["message"]
        payload: dict[str, Any] = {"timeout": wait, "allowed_updates": allowed}
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload, wait=wait)
        return [u for u in result if isinstance(u, dict)] if isinstance(result, list) else []
