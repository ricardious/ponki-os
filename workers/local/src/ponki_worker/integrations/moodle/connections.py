"""Persistent Moodle connection manager per user & local Worker (ADR-0027).

Reuses:
- ``ponki_worker.academic.session`` (``new_passport``, ``login_url``, ``parse_launch_link``)
  for official Moodle mobile-launch ``api_token`` flows with SSO/MFA;
- ``MoodleTargetStore`` (0600 local credential & cookie storage);
- ``MoodleRestTransport`` & ``BrowserMoodleTransport`` (adapted from MoodleSolver, MIT).

Never transmits passwords, cookies, quiz passwords, or tokens to Codex, OpenCode, MCP,
Telegram, FastAPI, or AI providers.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr

from ponki_contracts.benchmarks import MoodleAuthMode, MoodleConnectionStatus
from ponki_worker.academic.session import login_url, new_passport, parse_launch_link
from ponki_worker.integrations.moodle.errors import (
    MoodleError,
    MoodleManualAuthRequiredError,
    connection_status_for_error,
)
from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore
from ponki_worker.integrations.moodle.transports.base import MoodleTransport
from ponki_worker.integrations.moodle.transports.rest import MoodleRestTransport

StatusReportCallback = Callable[[str, MoodleConnectionStatus, str | None], Awaitable[None]]
ManualAuthNotifyCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ConnectionProbeResult:
    slug: str
    status: MoodleConnectionStatus
    detail: str | None
    relogin: bool = False
    requires_manual: bool = False
    challenge_url: str | None = None


class MoodleConnectionManager:
    """Coordinates auth modes, session reuse, expiry detection, manual SSO/2FA & status sync."""

    def __init__(
        self,
        config_dir: Path,
        *,
        status_callback: StatusReportCallback | None = None,
        notify_callback: ManualAuthNotifyCallback | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.store = MoodleTargetStore(config_dir)
        self.status_callback = status_callback
        self.notify_callback = notify_callback

    def prepare_profile_dir(self, target: MoodleLabTarget) -> Path:
        """Ensure the per-connection persistent browser profile directory exists with mode 0700."""
        pdir = target.effective_profile_dir(self.config_dir)
        pdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        pdir.chmod(0o700)
        return pdir

    async def report_status(
        self,
        slug: str,
        status: MoodleConnectionStatus,
        *,
        detail: str | None = None,
        challenge_url: str | None = None,
    ) -> MoodleLabTarget | None:
        now = datetime.now(UTC) if status is MoodleConnectionStatus.CONNECTED else None
        updated = self.store.update_status(slug, status, detail=detail, verified_at=now)
        if self.status_callback is not None:
            await self.status_callback(slug, status, detail)
        if (
            status is MoodleConnectionStatus.AWAITING_MANUAL_AUTH
            and self.notify_callback is not None
        ):
            await self.notify_callback(
                "manual_auth_required",
                {
                    "target": slug,
                    "status": status.value,
                    "detail": detail or "Intervención manual requerida (SSO / 2FA / sesión).",
                    "challenge_url": challenge_url,
                },
            )
        return updated

    def begin_mobile_token_auth(self, slug: str) -> tuple[str, str]:
        """Generate official Moodle mobile launch URL + passport (reusing academic/session.py)."""
        target = self.store.require_authorized(slug)
        passport = new_passport()
        url = login_url(target.base_url.rstrip("/"), passport)
        self.store.update_status(
            slug,
            MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
            detail="Esperando enlace de autorización Moodle (api_token)",
        )
        return url, passport

    def complete_mobile_token_auth(
        self, slug: str, *, launch_link: str, passport: str
    ) -> MoodleLabTarget:
        """Validate official Moodle launch link and persist the issued ``api_token`` (0600)."""
        target = self.store.require_authorized(slug)
        token = parse_launch_link(launch_link, site=target.base_url.rstrip("/"), passport=passport)
        updated = target.model_copy(
            update={
                "auth_mode": MoodleAuthMode.API_TOKEN,
                "rest_token": token,
                "connection_status": MoodleConnectionStatus.CONNECTED,
                "status_detail": "Token de servicios web Moodle configurado",
                "last_verified_at": datetime.now(UTC),
            }
        )
        self.store.save(updated)
        return updated

    async def begin_manual_browser_auth(
        self, slug: str, *, detail: str | None = None
    ) -> tuple[Path, str]:
        """Mark connection as awaiting manual auth and notify via Telegram."""
        target = self.store.require_authorized(slug)
        pdir = self.prepare_profile_dir(target)
        login_page = f"{target.base_url.rstrip('/')}/login/index.php"
        await self.report_status(
            slug,
            MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
            detail=detail
            or "Inicia sesión manualmente (SSO / 2FA) en el navegador persistente local",
            challenge_url=login_page,
        )
        return pdir, login_page

    async def complete_manual_browser_auth(
        self, slug: str, *, cookies: dict[str, str] | None = None
    ) -> MoodleLabTarget:
        """Persist refreshed cookies/profile after manual browser login and mark connected."""
        target = self.store.require_authorized(slug)
        pdir = self.prepare_profile_dir(target)
        merged_cookies = {**target.cookies, **(cookies or {})}
        updated = target.model_copy(
            update={
                "profile_dir": str(pdir),
                "cookies": merged_cookies,
                "connection_status": MoodleConnectionStatus.CONNECTED,
                "status_detail": "Sesión persistente autenticada manualmente",
                "last_verified_at": datetime.now(UTC),
            }
        )
        self.store.save(updated)
        if self.status_callback is not None:
            await self.status_callback(
                slug, MoodleConnectionStatus.CONNECTED, updated.status_detail
            )
        return updated

    def set_quiz_password(self, slug: str, quiz_id: str, password: str) -> MoodleLabTarget:
        """Store an additional quiz password locally (0600, never sent to API/Telegram/AI)."""
        return self.store.set_quiz_password(slug, quiz_id, SecretStr(password))

    async def probe_connection(
        self,
        slug: str,
        *,
        transport_override: MoodleTransport | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> ConnectionProbeResult:
        """Verify connection health, detect expired sessions/SSO/2FA and persist cookies."""
        target = self.store.require_authorized(slug)
        transport: MoodleTransport = transport_override or MoodleRestTransport(
            target, transport=http_transport
        )
        owns_transport = transport_override is None
        try:
            auth_info = await transport.authenticate()
            fresh_cookies = await transport.session_cookies()
            if fresh_cookies:
                self.store.update_cookies(slug, fresh_cookies)
            relogin = bool(auth_info.get("relogin"))
            detail = "Sesión recuperada automáticamente" if relogin else "Sesión activa verificada"
            await self.report_status(slug, MoodleConnectionStatus.CONNECTED, detail=detail)
            return ConnectionProbeResult(
                slug=slug,
                status=MoodleConnectionStatus.CONNECTED,
                detail=detail,
                relogin=relogin,
            )
        except MoodleManualAuthRequiredError as exc:
            await self.report_status(
                slug,
                MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
                detail=str(exc),
                challenge_url=exc.challenge_url,
            )
            return ConnectionProbeResult(
                slug=slug,
                status=MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
                detail=str(exc),
                requires_manual=True,
                challenge_url=exc.challenge_url,
            )
        except MoodleError as exc:
            st = connection_status_for_error(exc)
            await self.report_status(slug, st, detail=str(exc))
            return ConnectionProbeResult(
                slug=slug,
                status=st,
                detail=str(exc),
                requires_manual=st is MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
            )
        finally:
            if owns_transport:
                await transport.close()
