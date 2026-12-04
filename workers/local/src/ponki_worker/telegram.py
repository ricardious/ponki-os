"""Telegram for one private chat: notifications (ADR-0014) and the owner's messages (ADR-0015).

Plain text only: no parse mode, so names coming from Moodle cannot inject formatting or links.
The bot token is part of the request URL, so it never appears in errors or logs from here.
"""

import json
import logging
import stat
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


class TelegramError(PonkiError):
    """Telegram could not be reached or refused the message."""


class TelegramConfig(BaseModel):
    token: SecretStr
    chat_id: int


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

    async def send(self, text: str, *, silent: bool = False) -> None:
        for chunk in split(text):
            payload = {
                "chat_id": self._config.chat_id,
                "text": chunk,
                "link_preview_options": {"is_disabled": True},
                "disable_notification": silent,
            }
            await self._call("sendMessage", payload)

    async def typing(self) -> None:
        await self._call("sendChatAction", {"chat_id": self._config.chat_id, "action": "typing"})

    async def updates(self, offset: int | None, *, wait: int = 50) -> list[dict[str, Any]]:
        """Long polling. Only new messages: edits, channels and the rest are never requested."""
        payload: dict[str, Any] = {"timeout": wait, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        result = await self._call("getUpdates", payload, wait=wait)
        return [u for u in result if isinstance(u, dict)] if isinstance(result, list) else []
