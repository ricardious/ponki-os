"""Persistent browser service managing isolated per-attempt BrowserSessions (ADR-0027)."""

import asyncio
import importlib.util
import logging
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ponki_contracts.quizzes import MoodleAuthMode
from ponki_worker.integrations.moodle.errors import MoodleSessionError
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.integrations.moodle.transports.base import BrowserSession
from ponki_worker.integrations.moodle.transports.browser import (
    CamofoxBrowserSession,
    PlaywrightBrowserSession,
)

logger = logging.getLogger(__name__)


def _prepare_profile_dir(target: MoodleLabTarget, config_dir: Path | None) -> Path:
    profile = (
        Path(target.profile_dir).expanduser()
        if target.profile_dir
        else target.effective_profile_dir(config_dir or Path.home() / ".config" / "ponki")
    )
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    profile.chmod(0o700)
    return profile


def _ensure_valid_tmpdir() -> None:
    """Fall back to /tmp if inherited TMPDIR points to a missing directory (Playwright mkdtemp)."""
    raw = os.environ.get("TMPDIR")
    if raw and not Path(raw).is_dir():
        fallback = "/tmp" if Path("/tmp").is_dir() else tempfile.gettempdir()  # noqa: S108
        os.environ["TMPDIR"] = fallback


def playwright_installed() -> bool:
    return importlib.util.find_spec("playwright") is not None


def system_browser_binary() -> str | None:
    for candidate in ("chromium", "chromium-browser", "google-chrome", "firefox"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


@dataclass(slots=True)
class BrowserRuntimeInfo:
    playwright_available: bool
    system_browser: str | None
    camofox_configured: bool


class PersistentBrowserService:
    """Reuses a single Playwright browser process across runs with isolated contexts per attempt.

    Never starts a brand-new browser per question. Also supports Camofox Browser Service
    as an optional non-stealth HTTP adapter when ``target.browser_service_url`` is configured.
    """

    def __init__(self, *, headless: bool = True, timeout_ms: int = 30_000) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._active_sessions: list[BrowserSession] = []

    @staticmethod
    def probe(target: MoodleLabTarget | None = None) -> BrowserRuntimeInfo:
        return BrowserRuntimeInfo(
            playwright_available=playwright_installed(),
            system_browser=system_browser_binary(),
            camofox_configured=bool(target and target.browser_service_url),
        )

    async def start(self) -> None:
        if self._browser is not None:
            return
        if not playwright_installed():
            return
        from playwright.async_api import async_playwright

        _ensure_valid_tmpdir()
        self._pw = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": self.headless}
        chrome = system_browser_binary()
        if chrome and "chrome" in chrome:
            launch_kwargs["executable_path"] = chrome
        self._browser = await self._pw.chromium.launch(**launch_kwargs)

    async def new_session(
        self,
        target: MoodleLabTarget,
        *,
        attempt_scope: str,
        config_dir: Path | None = None,
    ) -> BrowserSession:
        """Create a BrowserSession (persistent profile or isolated per-attempt context)."""
        if target.browser_service_url:
            session = CamofoxBrowserSession(
                target.browser_service_url,
                user_key=f"ponki_{target.slug}_{attempt_scope[:12]}",
                initial_url=target.base_url,
                timeout_seconds=self.timeout_ms / 1000.0,
            )
            await session.open()
            self._active_sessions.append(session)
            return session

        if not playwright_installed():
            raise MoodleSessionError(
                "E_NO_TAB",
                "Playwright is not installed (install optional extra `browser`) and no "
                "browser_service_url is configured; use engine='rest' or install playwright",
            )
        if target.auth_mode is MoodleAuthMode.PERSISTENT_SESSION and (
            target.profile_dir or config_dir is not None
        ):
            from playwright.async_api import async_playwright

            if self._pw is None:
                _ensure_valid_tmpdir()
                self._pw = await async_playwright().start()
            profile = await asyncio.to_thread(_prepare_profile_dir, target, config_dir)
            launch_kwargs: dict[str, Any] = {
                "headless": self.headless,
                "ignore_https_errors": False,
            }
            chrome = system_browser_binary()
            if chrome and "chrome" in chrome:
                launch_kwargs["executable_path"] = chrome
            context = await self._pw.chromium.launch_persistent_context(
                str(profile), **launch_kwargs
            )
            cookie_url = target.base_url.rstrip("/") + "/"
            if target.cookies:
                existing = await context.cookies([cookie_url])
                if not existing:
                    cookie_entries = [
                        {"name": k, "value": v, "url": cookie_url}
                        for k, v in target.cookies.items()
                    ]
                    await context.add_cookies(cookie_entries)
            page = context.pages[0] if context.pages else await context.new_page()
            pw_session = PlaywrightBrowserSession(context, page, timeout_ms=self.timeout_ms)
            self._active_sessions.append(pw_session)
            return pw_session

        await self.start()
        if self._browser is None:
            raise MoodleSessionError("E_NO_TAB", "persistent browser failed to initialize")
        context = await self._browser.new_context(ignore_https_errors=False)
        if target.cookies:
            cookie_url = target.base_url.rstrip("/") + "/"
            cookie_entries = [
                {"name": k, "value": v, "url": cookie_url} for k, v in target.cookies.items()
            ]
            await context.add_cookies(cookie_entries)
        page = await context.new_page()
        pw_session = PlaywrightBrowserSession(context, page, timeout_ms=self.timeout_ms)
        self._active_sessions.append(pw_session)
        return pw_session

    async def close(self) -> None:
        for sess in list(self._active_sessions):
            try:
                await sess.close()
            except Exception as exc:
                logger.debug("Ignored browser session close error: %s", exc)
        self._active_sessions.clear()
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception as exc:
                logger.debug("Ignored browser close error: %s", exc)
            self._browser = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception as exc:
                logger.debug("Ignored playwright stop error: %s", exc)
            self._pw = None


async def open_manual_login_browser(
    target: MoodleLabTarget,
    *,
    login_url: str,
    wait_for_user: Callable[[], Awaitable[None]],
    config_dir: Path | None = None,
) -> dict[str, str]:
    """Open a visible persistent Chromium window for manual SSO/2FA login and capture cookies."""
    if not playwright_installed():
        raise MoodleSessionError(
            "E_NO_TAB",
            "Playwright no está instalado. Ejecuta: "
            "uv sync --all-packages --extra browser && uv run playwright install chromium",
        )
    from playwright.async_api import async_playwright

    profile = await asyncio.to_thread(_prepare_profile_dir, target, config_dir)
    launch_kwargs: dict[str, Any] = {
        "headless": False,
        "ignore_https_errors": False,
    }
    chrome = system_browser_binary()
    if chrome and "chrome" in chrome:
        launch_kwargs["executable_path"] = chrome

    _ensure_valid_tmpdir()
    pw = await async_playwright().start()
    context: Any = None
    cookies: dict[str, str] = {}
    try:
        context = await pw.chromium.launch_persistent_context(str(profile), **launch_kwargs)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(login_url)
        await wait_for_user()
        try:
            cookie_url = target.base_url.rstrip("/") + "/"
            raw_cookies = await context.cookies([cookie_url])
            cookies = {
                str(c["name"]): str(c["value"])
                for c in raw_cookies
                if c.get("name") and c.get("value") is not None
            }
        except Exception as exc:
            logger.debug("Could not read browser cookies before close: %s", exc)
    finally:
        if context is not None:
            try:
                await context.close()
            except Exception as exc:
                logger.debug("Ignored manual login context close error: %s", exc)
        try:
            await pw.stop()
        except Exception as exc:
            logger.debug("Ignored manual login playwright stop error: %s", exc)
    return cookies
