"""Signing in to the dashboard from Telegram or this PC (ADR-0029).

The administrator token never leaves the PC: it only asks the API for a one-use code.
"""

import hashlib
import hmac
import os
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_contracts.sessions import (
    LOGIN_CODE_TTL_MINUTES,
    SESSION_TTL_DAYS,
    LoginCodeResponse,
    format_login_code,
)
from ponki_worker.academic.session import write_private
from ponki_worker.dashboard import validate_origin
from ponki_worker.errors import PonkiError
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.telegram import Fmt

DASHBOARD_URL_ENV = "PONKI_DASHBOARD_URL"
DEFAULT_DASHBOARD_URL = "https://ponki-dashboard.pages.dev"
OPEN, CLOSE_ALL = ("entrar", "dashboard"), "cerrarsesiones"


def dashboard_url() -> str:
    return validate_origin(os.environ.get(DASHBOARD_URL_ENV) or DEFAULT_DASHBOARD_URL)


def login_link(url: str, code: str, *, pair: str | None = None) -> str:
    """The code travels in the fragment, which browsers never send to a server."""
    return f"{url}/#login={code}" + (f"&pair={pair}" if pair else "")


@dataclass
class DashboardAccess:
    """Admin calls behind /entrar and /cerrarsesiones; built by the CLI around PonkiClient."""

    create_code: Callable[[], Awaitable[LoginCodeResponse]]
    revoke_all: Callable[[], Awaitable[int]]
    url: str

    async def handle(self, command: str, *, html: bool) -> TelegramReply:
        fmt = Fmt(html=html)
        try:
            if command == CLOSE_ALL:
                closed = await self.revoke_all()
                return TelegramReply(f"🔒 Sesiones del dashboard cerradas: {closed}.")
            created = await self.create_code()
        except PonkiError as exc:
            return TelegramReply(f"⚠️ No pude hablar con la API: {fmt.esc(exc)}")
        return TelegramReply(
            f"🔐 {fmt.b('Entrar al dashboard')}\n"
            f"Toca el botón, o abre {fmt.code(self.url)} en otro equipo y escribe:\n\n"
            f"{fmt.code(format_login_code(created.code))}\n\n"
            f"Sirve una vez y vence en {LOGIN_CODE_TTL_MINUTES} minutos. La sesión dura "
            f"{SESSION_TTL_DAYS} días. No compartas el código.\n"
            f"/{CLOSE_ALL} cierra el dashboard en todos tus equipos.",
            {
                "inline_keyboard": [
                    [{"text": "Abrir dashboard", "url": login_link(self.url, created.code)}]
                ]
            },
        )


# ---------------------------------------------------------------- pairing with the local bridge


class _Pairing(BaseModel):
    sha256: str
    expires_at: AwareDatetime


class PairingStore:
    """One-use secret that lets the browser opened by ``ponki dashboard open`` get the bridge
    token, so the long-lived token never appears in a URL, the history or a process list."""

    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "dashboard.pair"

    def create(self, now: datetime | None = None) -> str:
        secret = secrets.token_urlsafe(32)
        expires = (now or datetime.now(UTC)) + timedelta(minutes=LOGIN_CODE_TTL_MINUTES)
        pairing = _Pairing(sha256=_digest(secret), expires_at=expires)
        write_private(self.path, pairing.model_dump_json())
        return secret

    def consume(self, secret: str, now: datetime | None = None) -> bool:
        try:
            pairing = _Pairing.model_validate_json(self.path.read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            return False
        if pairing.expires_at <= (now or datetime.now(UTC)):
            self.path.unlink(missing_ok=True)
            return False
        if not hmac.compare_digest(pairing.sha256, _digest(secret)):
            return False
        self.path.unlink(missing_ok=True)
        return True


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()
