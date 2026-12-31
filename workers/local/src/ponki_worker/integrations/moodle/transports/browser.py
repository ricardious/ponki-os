"""Browser transports: Playwright, Camofox (non-stealth), and grouped DOM Moodle driver.

Adapted from MoodleSolver's ``client.py`` & ``quizapi.py`` (MIT License), migrated
from aiohttp to HTTPX, using grouped single-call JS extraction (``extract_question.js``),
observable state waits instead of fixed sleeps, and explicit timeouts.
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ponki_contracts.moodle_url import LOCAL_HTTP_HOSTS, is_blocked_ssrf_ip
from ponki_contracts.quizzes import MoodleAuthMode, QuestionType, QuizQuestionRecord
from ponki_worker.integrations.moodle.auth import detect_auth_challenge, has_mfa_or_captcha
from ponki_worker.integrations.moodle.errors import (
    MoodleAccessDeniedError,
    MoodleAuthError,
    MoodleError,
    MoodleManualAuthRequiredError,
    MoodleQuizPasswordRequiredError,
    MoodleQuizUnavailableError,
    MoodleSessionError,
)
from ponki_worker.integrations.moodle.parser import (
    parse_extracted_dom,
    parse_remaining_ms,
    parse_review_html,
)
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.integrations.moodle.transports.base import (
    BrowserSession,
    QuizInfo,
    QuizPageState,
)

logger = logging.getLogger(__name__)
_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "extract_question.js"
_TRANSIENT_NAV_ERRORS = (
    "execution context was destroyed",
    "cannot find context with specified id",
    "most likely because of a navigation",
    "frame was detached",
    "navigation interrupted",
    "interrupted by another navigation",
)


def _is_transient_nav_error(exc: Exception) -> bool:
    msg = str(exc).casefold()
    return any(marker in msg for marker in _TRANSIENT_NAV_ERRORS)


def load_extract_script() -> str:
    return _SCRIPT_PATH.read_text(encoding="utf-8")


class PlaywrightBrowserSession:
    """Isolated Playwright BrowserContext + Page backed by a persistent Browser."""

    def __init__(self, context: Any, page: Any, *, timeout_ms: int = 30_000) -> None:
        self._context = context
        self._page = page
        self._timeout_ms = timeout_ms
        self._page.set_default_timeout(timeout_ms)

    async def _wait_for_settled_dom(self, timeout_ms: int = 8_000) -> None:
        try:
            await self._page.wait_for_load_state(
                "domcontentloaded", timeout=min(self._timeout_ms, timeout_ms)
            )
        except Exception as exc:
            logger.debug("Ignored wait_for_load_state error during navigation settle: %s", exc)

    async def evaluate(self, script: str) -> Any:
        last_exc: Exception | None = None
        for attempt in range(6):
            try:
                return await self._page.evaluate(script)
            except Exception as exc:
                if not _is_transient_nav_error(exc) or attempt == 5:
                    raise
                last_exc = exc
                logger.debug(
                    "Retrying page.evaluate after transient navigation (%d/5): %s",
                    attempt + 1,
                    exc,
                )
                await self._wait_for_settled_dom()
                await asyncio.sleep(min(0.4, 0.08 * (attempt + 1)))
        if last_exc is not None:
            raise last_exc
        return None

    async def navigate(self, url: str) -> None:
        try:
            await self._page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
        except Exception as exc:
            if not _is_transient_nav_error(exc) and "err_aborted" not in str(exc).casefold():
                raise
            logger.debug(
                "Page navigation interrupted by redirect, waiting for settled DOM: %s", exc
            )
            await self._wait_for_settled_dom()

    async def current_url(self) -> str:
        return str(self._page.url)

    async def screenshot(self, selector: str | None = None) -> bytes | None:
        try:
            if selector:
                locator = self._page.locator(selector).first
                if await locator.count() > 0:
                    return bytes(await locator.screenshot(timeout=5_000))
            que = self._page.locator(".que").first
            if await que.count() > 0:
                return bytes(await que.screenshot(timeout=5_000))
            return bytes(await self._page.screenshot(timeout=5_000))
        except Exception:
            return None

    async def cookies(self) -> dict[str, str]:
        try:
            items = await self._context.cookies()
            return {str(c["name"]): str(c["value"]) for c in items if "name" in c and "value" in c}
        except Exception:
            return {}

    async def close(self) -> None:
        try:
            await self._context.close()
        except Exception as exc:
            logger.debug("Ignored Playwright context close error: %s", exc)


class CamofoxBrowserSession:
    """HTTP Browser-as-a-Service session adapted from MoodleSolver ``AsyncTab`` over HTTPX.

    Anti-detection / stealth overrides are intentionally omitted: only authorized lab
    Moodle instances are supported.
    """

    def __init__(
        self,
        service_url: str,
        *,
        user_key: str,
        initial_url: str = "about:blank",
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._service_url = service_url.rstrip("/")
        self._user_key = user_key
        self._initial_url = initial_url
        self._timeout = timeout_seconds
        self._client = httpx.AsyncClient(
            base_url=self._service_url,
            timeout=timeout_seconds,
            transport=transport,
            follow_redirects=False,
        )
        self._tab_id: str | None = None

    async def open(self) -> None:
        if self._tab_id is not None:
            return
        resp = await self._client.post(
            "/tabs",
            json={"userId": self._user_key, "sessionKey": self._user_key, "url": self._initial_url},
        )
        if resp.status_code >= 400:
            raise MoodleSessionError(
                "E_NO_TAB", f"browser service returned HTTP {resp.status_code}"
            )
        data = resp.json()
        tab_id = data.get("tabId")
        if not tab_id:
            raise MoodleSessionError("E_NO_TAB", "browser service did not return tabId")
        self._tab_id = str(tab_id)

    async def _require_tab(self) -> str:
        if self._tab_id is None:
            await self.open()
        if self._tab_id is None:
            raise MoodleSessionError("E_NO_TAB", "browser tab could not be opened")
        return self._tab_id

    async def evaluate(self, script: str) -> Any:
        tab_id = await self._require_tab()
        resp = await self._client.post(
            f"/tabs/{tab_id}/evaluate",
            json={"userId": self._user_key, "expression": script},
        )
        if resp.status_code >= 400:
            raise MoodleSessionError("E_NO_TAB", f"evaluate failed HTTP {resp.status_code}")
        data = resp.json()
        return data.get("result")

    async def navigate(self, url: str) -> None:
        tab_id = await self._require_tab()
        resp = await self._client.post(
            f"/tabs/{tab_id}/navigate",
            json={"userId": self._user_key, "url": url},
        )
        if resp.status_code >= 400:
            raise MoodleSessionError("E_NO_TAB", f"navigate failed HTTP {resp.status_code}")

    async def current_url(self) -> str:
        tab_id = await self._require_tab()
        resp = await self._client.get(f"/tabs/{tab_id}/snapshot", params={"userId": self._user_key})
        if resp.status_code >= 400:
            return ""
        return str(resp.json().get("url") or "")

    async def screenshot(self, selector: str | None = None) -> bytes | None:
        return None

    async def cookies(self) -> dict[str, str]:
        return {}

    async def close(self) -> None:
        if self._tab_id is not None:
            try:
                await self._client.delete(
                    f"/tabs/{self._tab_id}", params={"userId": self._user_key}
                )
            except Exception as exc:
                logger.debug("Ignored browser service tab close error: %s", exc)
            self._tab_id = None
        await self._client.aclose()


class BrowserMoodleTransport:
    """High-level Moodle quiz driver built on any ``BrowserSession``."""

    def __init__(
        self,
        target: MoodleLabTarget,
        session: BrowserSession,
        *,
        wait_timeout_seconds: float = 15.0,
    ) -> None:
        self.target = target
        self.session = session
        self.wait_timeout_seconds = wait_timeout_seconds
        self._extract_js = load_extract_script()
        self._site = target.base_url.rstrip("/")
        self._login_hosts = target.effective_login_hosts()

    def _assert_same_site(self, url: str) -> None:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        if scheme and scheme not in ("http", "https"):
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"blocked navigation scheme {scheme!r}")
        if parsed.username or parsed.password:
            raise MoodleError("E_UNAUTHORIZED_TARGET", "embedded credentials in URL are blocked")
        host = (parsed.hostname or "").lower()
        if host and host not in self.target.effective_allowed_hosts():
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"blocked navigation to host {host!r}")
        if scheme == "http" and host and host not in LOCAL_HTTP_HOSTS:
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"plain HTTP blocked for {host!r}")
        if host and host not in LOCAL_HTTP_HOSTS and is_blocked_ssrf_ip(host, allow_local=False):
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"SSRF blocked private IP {host!r}")

    async def _navigate_checked(self, url: str, *, wait_seconds: float = 8.0) -> str:
        self._assert_same_site(url)
        await self.session.navigate(url)
        await self._wait_for_condition(
            "document.readyState !== 'loading'", wait_seconds=wait_seconds
        )
        final_url = await self.session.current_url()
        if final_url:
            self._assert_same_site(final_url)
        return final_url

    async def _wait_for_condition(
        self, js_predicate: str, *, wait_seconds: float | None = None
    ) -> bool:
        deadline = asyncio.get_running_loop().time() + (wait_seconds or self.wait_timeout_seconds)
        delay = 0.02
        while asyncio.get_running_loop().time() < deadline:
            try:
                ok = await self.session.evaluate(js_predicate)
                if ok:
                    return True
            except Exception as exc:
                logger.debug("Condition check deferred during browser wait: %s", exc)
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(delay, remaining))
            delay = min(0.08, delay * 2.0)
        return False

    async def _is_authenticated(self) -> bool:
        js = """(() => {
            const href = String(location.href || '').toLowerCase();
            if (
                href.includes('/login/index.php') ||
                href.includes('/auth/oauth2/') ||
                href.includes('/auth/saml2/') ||
                href.includes('/local/oauthalternateloginurl/')
            ) {
                return false;
            }
            if (document.querySelector('a[href*="logout.php"], .usertext, .userinitials')) {
                return true;
            }
            const uid = document.querySelector('[data-userid]');
            const val = uid ? String(uid.getAttribute('data-userid') || '').trim() : '';
            return Boolean(val && val !== '0' && val !== '1');
        })()"""
        return bool(await self.session.evaluate(js))

    def _is_authorized_login_url(self, url: str) -> bool:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()
        if not host or host not in self._login_hosts:
            return False
        if scheme == "https":
            return True
        return scheme == "http" and host in LOCAL_HTTP_HOSTS

    async def _try_fill_login_form(self, cur_url: str, cur_html: str) -> bool:
        """Auto-fill username/password on Moodle or an explicitly authorized external login host.

        Strictly refuses any page with MFA/2FA/CAPTCHA or any host not in ``_login_hosts``.
        """
        if not (self.target.username and self.target.password):
            return False
        if has_mfa_or_captcha(cur_url, cur_html):
            raise MoodleManualAuthRequiredError(
                "2FA / MFA o CAPTCHA detectado; requiere autenticación manual",
                challenge_url=cur_url,
            )
        if not self._is_authorized_login_url(cur_url):
            return False

        user_js = json.dumps(self.target.username, ensure_ascii=False)
        pass_js = json.dumps(self.target.password.get_secret_value(), ensure_ascii=False)
        submit_js = f"""(() => {{
            const isVis = (el) => {{
                if (!el || el.disabled || el.readOnly) return false;
                const st = window.getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden') return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            }};
            const setVal = (el, val) => {{
                const proto = window.HTMLInputElement && window.HTMLInputElement.prototype;
                const desc = proto ? Object.getOwnPropertyDescriptor(proto, 'value') : null;
                if (desc && desc.set) desc.set.call(el, val);
                else el.value = val;
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
            }};
            const pwdInputs = [...document.querySelectorAll('input[type=password]')].filter(
                el => isVis(el)
                    && !String(el.name || '').toLowerCase().includes('quizpassword')
                    && el.id !== 'id_quizpassword'
            );
            const p = pwdInputs[0];
            if (!p) return 'nopwd';
            const form = p.closest('form') || document;
            const userSel = (
                '#username, input[name=username], input[name=user], input[name=usuario], '
                + 'input[name=carnet], input[name=carne], input[name=login], '
                + 'input[name=email], input[type=email], input[type=text], input:not([type])'
            );
            const u = [...form.querySelectorAll(userSel)].find(
                el => el !== p && isVis(el) && String(el.type || 'text').toLowerCase() !== 'search'
            );
            if (!u) return 'nouser';
            setVal(u, {user_js});
            setVal(p, {pass_js});
            const btnSel = (
                '#loginbtn, button[type=submit], input[type=submit], '
                + 'button.btn-primary, input.btn-primary, button:not([type=button])'
            );
            const btn = [...form.querySelectorAll(btnSel)].find(isVis);
            if (btn) {{
                btn.click();
                return 'submitted';
            }}
            if (form && typeof form.requestSubmit === 'function') {{
                form.requestSubmit();
                return 'submitted';
            }}
            if (form && typeof form.submit === 'function') {{
                form.submit();
                return 'submitted';
            }}
            return 'nobtn';
        }})()"""
        res = await self.session.evaluate(submit_js)
        if res != "submitted":
            return False

        site_host = (urlparse(self._site).hostname or "").lower()
        site_host_js = json.dumps(site_host)
        ok = await self._wait_for_condition(
            f"""(() => {{
                const href = String(location.href || '').toLowerCase();
                if ((location.hostname || '').toLowerCase() !== {site_host_js}) return false;
                if (
                    href.includes('/login/index.php') ||
                    href.includes('/auth/oauth2/') ||
                    href.includes('/auth/saml2/') ||
                    href.includes('/local/oauthalternateloginurl/')
                ) return false;
                if (document.querySelector('a[href*="logout.php"], .usertext, .userinitials')) {{
                    return true;
                }}
                const uid = document.querySelector('[data-userid]');
                const val = uid ? String(uid.getAttribute('data-userid') || '').trim() : '';
                return Boolean(val && val !== '0' && val !== '1');
            }})()""",
            wait_seconds=15.0,
        )
        after_url = await self.session.current_url()
        after_html = str(await self.session.evaluate("document.documentElement.outerHTML") or "")
        if has_mfa_or_captcha(after_url, after_html):
            raise MoodleManualAuthRequiredError(
                "2FA / MFA o CAPTCHA requerido tras el inicio de sesión",
                challenge_url=after_url,
            )
        return bool(ok or await self._is_authenticated())

    async def authenticate(self) -> dict[str, Any]:
        if self.target.auth_mode is MoodleAuthMode.PERSISTENT_SESSION:
            # Check /my/ first so Moodle OAuth2 alternate-login plugins do not force an SSO redirect
            # when the persistent profile already holds an active Moodle session.
            probe_url = f"{self._site}/my/"
            self._assert_same_site(probe_url)
            await self.session.navigate(probe_url)
            await self._wait_for_condition("document.readyState !== 'loading'", wait_seconds=8.0)
            if await self._is_authenticated():
                return {"authenticated": True, "relogin": False}

            # Allow silent SSO (active IdP cookies in the persistent profile) to complete redirects
            # back to the Moodle campus before declaring manual auth required.
            silent_ok = await self._wait_for_condition(
                """(() => {
                    const href = String(location.href || '').toLowerCase();
                    if (
                        href.includes('/login/index.php') ||
                        href.includes('/auth/oauth2/') ||
                        href.includes('/auth/saml2/') ||
                        href.includes('/local/oauthalternateloginurl/')
                    ) {
                        return false;
                    }
                    if (document.querySelector('a[href*="logout.php"], .usertext, .userinitials')) {
                        return true;
                    }
                    const uid = document.querySelector('[data-userid]');
                    const val = uid ? String(uid.getAttribute('data-userid') || '').trim() : '';
                    return Boolean(val && val !== '0' && val !== '1');
                })()""",
                wait_seconds=12.0,
            )
            if silent_ok or await self._is_authenticated():
                return {"authenticated": True, "relogin": True}

            cur_url = await self.session.current_url()
            cur_html = str(await self.session.evaluate("document.documentElement.outerHTML") or "")
            if has_mfa_or_captcha(cur_url, cur_html):
                raise MoodleManualAuthRequiredError(
                    "2FA / MFA o CAPTCHA requerido; inicia sesión manualmente",
                    challenge_url=cur_url or probe_url,
                )
            if await self._try_fill_login_form(cur_url, cur_html):
                return {"authenticated": True, "relogin": True}
            if (
                self.target.username
                and self.target.password
                and self.target.allowed_login_hosts
                and "login/index.php" in (cur_url or "").casefold()
            ):
                clicked_sso = await self.session.evaluate(
                    """(() => {
                        const link = document.querySelector(
                            'a[href*="auth/oauth2"], a[href*="auth/saml2"], '
                            + 'a[href*="auth/cas"], a[href*="oauthalternateloginurl"]'
                        );
                        if (!link) return false;
                        link.click();
                        return true;
                    })()"""
                )
                if clicked_sso:
                    await self._wait_for_condition(
                        "document.readyState !== 'loading' && "
                        "Boolean(document.querySelector('input[type=password]') "
                        "|| document.querySelector('a[href*=\"logout.php\"], .usertext'))",
                        wait_seconds=12.0,
                    )
                    if await self._is_authenticated():
                        return {"authenticated": True, "relogin": True}
                    sso_url = await self.session.current_url()
                    sso_html = str(
                        await self.session.evaluate("document.documentElement.outerHTML") or ""
                    )
                    if await self._try_fill_login_form(sso_url, sso_html):
                        return {"authenticated": True, "relogin": True}

            challenge = detect_auth_challenge(cur_url, cur_html)
            if challenge and challenge.error_code == "E_MANUAL_AUTH_REQUIRED":
                raise MoodleManualAuthRequiredError(
                    challenge.reason, challenge_url=challenge.challenge_url
                )
            if not (self.target.username and self.target.password):
                raise MoodleManualAuthRequiredError(
                    "La sesión persistente requiere autenticación manual (SSO / 2FA) "
                    "en el navegador",
                    challenge_url=cur_url or probe_url,
                )

        login_url = f"{self._site}/login/index.php"
        self._assert_same_site(login_url)
        await self.session.navigate(login_url)
        await self._wait_for_condition("document.readyState !== 'loading'", wait_seconds=8.0)

        if await self._is_authenticated():
            return {"authenticated": True, "relogin": False}

        cur_url = await self.session.current_url()
        cur_html = str(await self.session.evaluate("document.documentElement.outerHTML") or "")
        if has_mfa_or_captcha(cur_url, cur_html):
            raise MoodleManualAuthRequiredError(
                "2FA / MFA o CAPTCHA requerido; inicia sesión manualmente",
                challenge_url=cur_url or login_url,
            )
        if await self._try_fill_login_form(cur_url, cur_html):
            return {"authenticated": True, "relogin": True}

        challenge = detect_auth_challenge(cur_url, cur_html)
        if challenge and challenge.error_code == "E_MANUAL_AUTH_REQUIRED":
            raise MoodleManualAuthRequiredError(
                challenge.reason, challenge_url=challenge.challenge_url
            )
        if not (self.target.username and self.target.password):
            raise MoodleManualAuthRequiredError(
                "La sesión requiere autenticación manual (SSO / 2FA) en el navegador",
                challenge_url=cur_url or login_url,
            )
        raise MoodleManualAuthRequiredError(
            "Moodle login form not found or host not authorized for auto-login; "
            "requiere login manual",
            challenge_url=cur_url or login_url,
        )

    async def get_quiz_info(self, quiz_id: str) -> QuizInfo:
        url = f"{self._site}/mod/quiz/view.php?id={quiz_id}"
        self._assert_same_site(url)
        await self.session.navigate(url)
        await self._wait_for_condition("document.readyState !== 'loading'", wait_seconds=8.0)
        raw = await self.session.evaluate(
            """(() => {
                const text = document.body ? document.body.innerText : '';
                const title = (document.querySelector('h1, h2') || {}).textContent || '';
                const startForm = document.querySelector('form[action*="startattempt.php"]');
                const contBtn = [...document.querySelectorAll('button, input[type=submit], a')]
                    .find(el => {
                        const label = el.textContent || el.value || '';
                        return /continue|continuar|reanudar|продолжить/i.test(label);
                    });
                const mAtt = document.documentElement.innerHTML.match(/attempt=(\\d+)/);
                return JSON.stringify({
                    title: title.trim(),
                    text: text.slice(0, 4000),
                    can_start: Boolean(startForm),
                    can_continue: Boolean(contBtn),
                    attempt_id: mAtt ? mAtt[1] : null,
                });
            })()"""
        )
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        text = str(data.get("text") or "")
        low = text.casefold()
        unavailable = any(
            w in low for w in ("not currently available", "no está disponible", "недоступен")
        )
        m_left = re.search(
            r"(?:Attempts allowed|Intentos permitidos|Разрешено попыток)\s*:\s*(\d+)",
            text,
            re.IGNORECASE,
        )
        return QuizInfo(
            quiz_id=quiz_id,
            title=str(data.get("title") or ""),
            available=not unavailable,
            can_start=bool(data.get("can_start")),
            can_continue=bool(data.get("can_continue")),
            attempts_left=int(m_left.group(1)) if m_left else None,
            attempt_id=data.get("attempt_id"),
            time_limit_ms=parse_remaining_ms(text),
        )

    async def start_or_resume_attempt(
        self,
        quiz_id: str,
        *,
        attempt_id: str | None = None,
        start_page: int | None = None,
    ) -> str:
        if attempt_id:
            cmid_part = f"&cmid={quiz_id}" if quiz_id.isdigit() else ""
            page_num = start_page if start_page is not None else 0
            attempt_url = (
                f"{self._site}/mod/quiz/attempt.php?attempt={attempt_id}{cmid_part}&page={page_num}"
            )
            final_url = await self._navigate_checked(attempt_url, wait_seconds=12.0)
            await self._wait_for_condition(
                "document.readyState !== 'loading' && ("
                "Boolean(document.querySelector('.que')) || "
                "location.href.includes('summary.php') || "
                "location.href.includes('review.php'))",
                wait_seconds=10.0,
            )
            m = re.search(r"attempt=(\d+)", final_url)
            return m.group(1) if m else attempt_id

        url = f"{self._site}/mod/quiz/view.php?id={quiz_id}"
        view_url = await self._navigate_checked(url, wait_seconds=10.0)
        await self._wait_for_condition("document.readyState === 'complete'", wait_seconds=6.0)
        view_html = str(await self.session.evaluate("document.documentElement.outerHTML") or "")
        view_ch = detect_auth_challenge(view_url, view_html)
        if view_ch:
            if view_ch.error_code == "E_ACCESS_DENIED":
                raise MoodleAccessDeniedError(view_ch.reason)
            if view_ch.error_code == "E_QUIZ_CLOSED":
                raise MoodleQuizUnavailableError(view_ch.reason)
            if view_ch.error_code == "E_MANUAL_AUTH_REQUIRED":
                raise MoodleManualAuthRequiredError(
                    view_ch.reason, challenge_url=view_ch.challenge_url
                )

        quiz_pwd = self.target.quiz_password_for(quiz_id)
        pwd_js = json.dumps(quiz_pwd, ensure_ascii=False) if quiz_pwd is not None else "null"
        action = await self.session.evaluate(
            f"""(() => {{
                const pwdSel = 'input[name=quizpassword], #id_quizpassword';
                const pwdInput = document.querySelector(pwdSel);
                if (pwdInput) {{
                    const val = {pwd_js};
                    if (!val) return 'need_password';
                    pwdInput.value = val;
                    const form = pwdInput.closest('form');
                    const btnSel = 'button[type=submit], input[type=submit]';
                    const btn = form ? form.querySelector(btnSel) : null;
                    if (btn) btn.click(); else if (form) form.submit();
                    return 'password_submitted';
                }}
                const subSel = 'form button[type=submit], form input[type=submit]';
                const submits = [...document.querySelectorAll(subSel)];
                const cont = submits.find(el => {{
                    const label = el.textContent || el.value || '';
                    return /continue|continuar|reanudar|продолжить/i.test(label);
                }});
                if (cont) {{
                    cont.click();
                    return 'resumed';
                }}
                const startForm = document.querySelector('form[action*="startattempt.php"]');
                if (startForm) {{
                    const btn = startForm.querySelector('button[type=submit], input[type=submit]');
                    if (btn) btn.click(); else startForm.submit();
                    return 'started';
                }}
                const anyAtt = submits.find(el => {{
                    const label = el.textContent || el.value || '';
                    return /attempt|intento/i.test(label);
                }});
                if (anyAtt) {{
                    anyAtt.click();
                    return 'resumed';
                }}
                return 'none';
            }})()"""
        )
        if action == "need_password":
            raise MoodleQuizPasswordRequiredError(
                f"El cuestionario {quiz_id} requiere contraseña adicional",
                quiz_id=quiz_id,
            )
        if action == "none":
            raise MoodleError("E_NO_ATTEMPT", f"could not start or resume quiz {quiz_id}")

        # Timed or password-protected Moodle quizzes open a confirmation/preflight dialog after
        # clicking "Attempt quiz now" (Bootstrap modal, YUI .moodle-dialogue, or
        # form#mod_quiz_preflight_form with #id_submitbutton).
        modal_or_attempt_js = """(() => {
            if (
                document.readyState !== 'loading' &&
                !location.href.includes('startattempt.php') &&
                (Boolean(document.querySelector('.que')) ||
                 location.href.includes('summary.php') ||
                 location.href.includes('review.php'))
            ) {
                return true;
            }
            const isVis = (el) => {
                if (!el) return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            };
            const preflight = document.querySelector(
                '#mod_quiz_preflight_form, #id_quizpassword, input[name=quizpassword], '
                + '#id_submitbutton, input[name=submitbutton]'
            );
            if (isVis(preflight)) return true;
            const dialogs = [...document.querySelectorAll(
                '.modal.show, [role="dialog"], [data-region="modal"], '
                + '.moodle-dialogue-wrap, .moodle-dialogue, .moodle-dialogue-confirm'
            )];
            return dialogs.some(d => isVis(d) && d.querySelector(
                '#id_submitbutton, input[name=submitbutton], input[type=submit], '
                + 'button[type=submit], button.btn-primary, input.btn-primary, '
                + 'button[data-action=save], input[type=button]'
            ));
        })()"""
        await self._wait_for_condition(modal_or_attempt_js, wait_seconds=10.0)

        modal_action = await self.session.evaluate(
            f"""(() => {{
                if (
                    location.pathname.endsWith('/attempt.php')
                    || document.querySelector('.que')
                ) {{
                    return 'already_in_attempt';
                }}
                const isVis = (el) => {{
                    if (!el) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }};
                const pwdSel = 'input[name=quizpassword], #id_quizpassword';
                const pwdInput = document.querySelector(pwdSel);
                if (pwdInput && isVis(pwdInput)) {{
                    const val = {pwd_js};
                    if (!val) return 'need_password';
                    pwdInput.value = val;
                    pwdInput.dispatchEvent(new Event('input', {{bubbles: true}}));
                    pwdInput.dispatchEvent(new Event('change', {{bubbles: true}}));
                    const form = pwdInput.closest('form');
                    const subSel = (
                        '#id_submitbutton, input[name=submitbutton], '
                        + 'button[type=submit], input[type=submit]'
                    );
                    const btn = form ? form.querySelector(subSel) : null;
                    if (btn) btn.click(); else if (form) form.submit();
                    return 'modal_password_submitted';
                }}
                const preflight = document.querySelector('#mod_quiz_preflight_form');
                if (preflight && isVis(preflight)) {{
                    const pBtn = preflight.querySelector(
                        '#id_submitbutton, input[name=submitbutton], '
                        + 'input[type=submit], button[type=submit]'
                    );
                    if (pBtn) {{ pBtn.click(); return 'preflight_confirmed'; }}
                    preflight.submit();
                    return 'preflight_submitted';
                }}
                const directSubmit = [...document.querySelectorAll(
                    '#id_submitbutton, input[name=submitbutton]'
                )].find(isVis);
                if (directSubmit) {{
                    directSubmit.click();
                    return 'submitbutton_confirmed';
                }}
                const modalRoots = [...document.querySelectorAll(
                    '.modal.show, [role="dialog"], [data-region="modal"], '
                    + '.moodle-dialogue-wrap, .moodle-dialogue, .moodle-dialogue-confirm'
                )].filter(isVis);
                const confirmRe = (
                    /start|comenzar|iniciar|continuar|continue|attempt|intento|aceptar|ok/i
                );
                for (const modalRoot of modalRoots) {{
                    const candidates = [...modalRoot.querySelectorAll(
                        '#id_submitbutton, input[name=submitbutton], input[type=submit], '
                        + 'button[type=submit], button.btn-primary, input.btn-primary, '
                        + 'button[data-action=save], input[type=button]'
                    )].filter(isVis);
                    const confirmBtn = candidates.find(el => {{
                        const label = (el.textContent || el.value || '').trim();
                        return confirmRe.test(label);
                    }}) || candidates[0];
                    if (confirmBtn) {{
                        confirmBtn.click();
                        return 'modal_confirmed';
                    }}
                }}
                return 'no_modal';
            }})()"""
        )
        if modal_action == "need_password":
            raise MoodleQuizPasswordRequiredError(
                f"El cuestionario {quiz_id} requiere contraseña adicional",
                quiz_id=quiz_id,
            )

        reached = await self._wait_for_condition(
            "document.readyState !== 'loading' && ("
            "Boolean(document.querySelector('.que')) || "
            "location.href.includes('summary.php') || "
            "location.href.includes('review.php'))",
            wait_seconds=15.0,
        )
        cur_url = await self.session.current_url()
        if not reached:
            cur_html = str(await self.session.evaluate("document.documentElement.outerHTML") or "")
            post_ch = detect_auth_challenge(cur_url, cur_html)
            if post_ch:
                if post_ch.error_code == "E_QUIZ_PASSWORD_REQUIRED":
                    raise MoodleQuizPasswordRequiredError(post_ch.reason, quiz_id=quiz_id)
                if post_ch.error_code == "E_MANUAL_AUTH_REQUIRED":
                    raise MoodleManualAuthRequiredError(
                        post_ch.reason, challenge_url=post_ch.challenge_url
                    )
                if post_ch.error_code == "E_ACCESS_DENIED":
                    raise MoodleAccessDeniedError(post_ch.reason)
                if post_ch.error_code == "E_QUIZ_CLOSED":
                    raise MoodleQuizUnavailableError(post_ch.reason)
            safe_path = urlparse(cur_url).path or "/"
            raise MoodleError(
                "E_NO_ATTEMPT",
                f"quiz attempt page did not load "
                f"(action={action}, modal={modal_action}, path={safe_path})",
            )
        self._assert_same_site(cur_url)
        m = re.search(r"attempt=(\d+)", cur_url)
        return m.group(1) if m else f"quiz-{quiz_id}"

    async def read_page(self) -> QuizPageState:
        raw = await self.session.evaluate(self._extract_js)
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
        url = str(data.get("url") or await self.session.current_url())
        if data.get("is_login"):
            raise MoodleAuthError("session redirected to Moodle login page")
        questions = parse_extracted_dom(data, base_url=self._site)
        if not questions and "/attempt.php" in url and not data.get("is_summary"):
            # Guard against late-hydrated DOM right after navigation into attempt.php.
            appeared = await self._wait_for_condition(
                "document.readyState !== 'loading' && Boolean(document.querySelector('.que'))",
                wait_seconds=5.0,
            )
            if appeared:
                raw = await self.session.evaluate(self._extract_js)
                data = json.loads(raw) if isinstance(raw, str) else (raw or {})
                url = str(data.get("url") or await self.session.current_url())
                questions = parse_extracted_dom(data, base_url=self._site)
        nav = data.get("navigation") or {}
        return QuizPageState(
            url=url,
            attempt_id=data.get("attempt_id"),
            page=int(data.get("page") or 0),
            questions=questions,
            remaining_ms=data.get("remaining_ms"),
            is_summary=bool(data.get("is_summary")),
            is_finished=bool(data.get("is_review")),
            has_next=bool(nav.get("has_next") or nav.get("has_finish")),
            has_prev=bool(nav.get("has_prev")),
            is_sequential=bool(nav.get("is_sequential")),
            raw_navigation=nav,
        )

    async def apply_answer(
        self,
        question: QuizQuestionRecord,
        *,
        selected: list[int],
        text: str | None,
        fields: dict[str, str],
    ) -> dict[str, Any]:
        raw_qid = str(question.metadata.get("raw_qid") or question.question_id)
        qid_js = json.dumps(raw_qid)

        if question.question_type in (
            QuestionType.SINGLE_CHOICE,
            QuestionType.MULTIPLE_CHOICE,
            QuestionType.TRUE_FALSE,
        ):
            sel_js = json.dumps(selected)
            is_multi = "true" if question.question_type is QuestionType.MULTIPLE_CHOICE else "false"
            js = f"""(() => {{
                const q = document.getElementById({qid_js}) || document.querySelector('.que');
                if (!q) return JSON.stringify({{ok: false, reason: 'no_question'}});
                const sel = '.answer input[type=radio], .answer input[type=checkbox]';
                const ins = [...q.querySelectorAll(sel)].filter(
                    el => !String(el.name || '').includes('clear')
                        && !el.closest('.qtype_multichoice_clearchoice')
                );
                const want = new Set({sel_js});
                let applied = 0;
                ins.forEach((el, idx) => {{
                    const should = want.has(idx);
                    if ({is_multi}) {{
                        if (Boolean(el.checked) !== should) el.click();
                        if (Boolean(el.checked) === should) applied++;
                    }} else if (should) {{
                        if (!el.checked) el.click();
                        if (el.checked) applied++;
                    }}
                }});
                return JSON.stringify({{ok: applied > 0, applied}});
            }})()"""
            raw = await self.session.evaluate(js)
            return json.loads(raw) if isinstance(raw, str) else (raw or {"ok": False})

        if question.question_type in (QuestionType.TEXT, QuestionType.NUMERIC):
            val_js = json.dumps(text or "", ensure_ascii=False)
            js = f"""(() => {{
                const q = document.getElementById({qid_js}) || document.querySelector('.que');
                if (!q) return JSON.stringify({{ok: false, reason: 'no_question'}});
                const sel = '.answer input[type=text], .answer input[type=number], '
                    + '.answer textarea, input[type=text], textarea';
                const el = [...q.querySelectorAll(sel)]
                    .filter(x => !String(x.name || '').includes('sesskey'))[0];
                const val = {val_js};
                let ok = false;
                if (el) {{
                    el.value = val;
                    el.dispatchEvent(new Event('input', {{bubbles: true}}));
                    el.dispatchEvent(new Event('change', {{bubbles: true}}));
                    el.dispatchEvent(new Event('blur', {{bubbles: true}}));
                    ok = el.value === val;
                }}
                // Sync Moodle Atto rich-text editor if present so form submit keeps the essay.
                const atto = q.querySelector('.editor_atto_content[contenteditable="true"]');
                if (atto) {{
                    atto.textContent = val;
                    atto.dispatchEvent(new Event('input', {{bubbles: true}}));
                    atto.dispatchEvent(new Event('blur', {{bubbles: true}}));
                    if (el) el.value = val;
                    ok = true;
                }}
                // Sync Moodle TinyMCE editor if present.
                if (el && el.id && window.tinymce && window.tinymce.get) {{
                    const ed = window.tinymce.get(el.id);
                    if (ed) {{
                        ed.setContent(val);
                        if (ed.save) ed.save();
                        ok = true;
                    }}
                }} else {{
                    const ifrSel = 'iframe.tox-edit-area__iframe, iframe.mceIframe';
                    const iframe = q.querySelector(ifrSel);
                    if (iframe && iframe.contentDocument && iframe.contentDocument.body) {{
                        iframe.contentDocument.body.textContent = val;
                        if (el) el.value = val;
                        ok = true;
                    }}
                }}
                if (!el && !ok) return JSON.stringify({{ok: false, reason: 'no_input'}});
                return JSON.stringify({{ok}});
            }})()"""
            raw = await self.session.evaluate(js)
            return json.loads(raw) if isinstance(raw, str) else (raw or {"ok": False})

        if question.question_type in (QuestionType.SELECT, QuestionType.MATCHING):
            fields_js = json.dumps(fields, ensure_ascii=False)
            meta_selects_js = json.dumps(question.metadata.get("selects") or [], ensure_ascii=False)
            js = f"""(() => {{
                const q = document.getElementById({qid_js}) || document.querySelector('.que');
                if (!q) return JSON.stringify({{ok: false, reason: 'no_question'}});
                const want = {fields_js};
                const metaSelects = {meta_selects_js};
                const placeInputs = [...q.querySelectorAll(
                    'input.placeinput, input[type=hidden][class*=place]'
                )].filter(x => x.name);
                if (placeInputs.length > 0) {{
                    const dragNodes = [...q.querySelectorAll('.draghome')];
                    const choiceMap = [];
                    dragNodes.forEach((node, di) => {{
                        const cls = node.className || '';
                        const mc = cls.match(/\\bchoice(\\d+)\\b/);
                        const value = mc ? mc[1] : String(di + 1);
                        let label = (node.textContent || '').replace(/\\s+/g, ' ').trim();
                        if (!label) {{
                            const img = node.querySelector('img');
                            label = img ? (img.alt || '').trim() : '';
                        }}
                        choiceMap.push({{value, label, labelLow: label.toLowerCase()}});
                    }});
                    let applied = 0;
                    placeInputs.forEach((inp, idx) => {{
                        const cls = inp.className || '';
                        const mp = cls.match(/\\bplace(\\d+)\\b/);
                        const placeNum = mp ? mp[1] : String(idx + 1);
                        const meta = metaSelects[idx] || {{}};
                        const desired = (
                            want[inp.name]
                            ?? want[meta.prompt || '']
                            ?? want[`Zona ${{placeNum}}`]
                            ?? want[`place${{placeNum}}`]
                            ?? want[String(idx)]
                            ?? want[`field_${{idx}}`]
                        );
                        if (desired === undefined) return;
                        const desiredStr = String(desired).trim();
                        const desiredLow = desiredStr.toLowerCase();
                        const metaOpts = meta.options || [];
                        const fromMeta = metaOpts.find(
                            o => String(o.value) === desiredStr
                                || String(o.label || '').trim().toLowerCase() === desiredLow
                        );
                        const fromDom = choiceMap.find(
                            c => c.value === desiredStr || c.labelLow === desiredLow
                        );
                        const chosenVal = fromMeta
                            ? String(fromMeta.value)
                            : (fromDom ? fromDom.value : null);
                        if (!chosenVal) return;
                        inp.value = chosenVal;
                        inp.dispatchEvent(new Event('input', {{bubbles: true}}));
                        inp.dispatchEvent(new Event('change', {{bubbles: true}}));
                        const dropEl = q.querySelector(
                            `.drop.place${{placeNum}}, .place${{placeNum}}.drop`
                        );
                        if (dropEl) {{
                            dropEl.textContent = fromMeta
                                ? String(fromMeta.label || chosenVal)
                                : (fromDom ? fromDom.label : desiredStr);
                        }}
                        applied++;
                    }});
                    return JSON.stringify({{ok: applied > 0, applied, mode: 'dragdrop'}});
                }}

                const selects = [...q.querySelectorAll('.answer select, select')]
                    .filter(s => !s.closest('.othernav, #quiznav, nav'));
                let applied = 0;
                selects.forEach((s, idx) => {{
                    const row = s.closest('tr, .d-flex, li, p');
                    const promptEl = row ? row.querySelector('td.text, .text, label') : null;
                    const prompt = (promptEl ? promptEl.textContent : '').trim();
                    const desired = (
                        want[s.name] ?? want[prompt] ?? want[String(idx)] ?? want[`field_${{idx}}`]
                    );
                    if (desired === undefined) return;
                    const desiredLow = String(desired).trim().toLowerCase();
                    const opt = [...s.options].find(
                        o => o.value === String(desired)
                            || o.textContent.trim().toLowerCase() === desiredLow
                    );
                    if (opt) {{
                        s.value = opt.value;
                        s.dispatchEvent(new Event('change', {{bubbles: true}}));
                        applied++;
                    }}
                }});
                return JSON.stringify({{ok: applied > 0, applied}});
            }})()"""
            raw = await self.session.evaluate(js)
            return json.loads(raw) if isinstance(raw, str) else (raw or {"ok": False})

        return {"ok": False, "reason": "unsupported"}

    async def next_page(self) -> QuizPageState:
        before_url = await self.session.current_url()
        before_qid = await self.session.evaluate(
            "(() => {"
            " const q = document.querySelector('.que');"
            " return q ? (q.id || q.innerText.slice(0, 60)) : '';"
            " })()"
        )
        clicked = await self.session.evaluate(
            """(() => {
                const sel = 'input[name=next], button[name=next], '
                    + 'input[name=finishattempt], button[name=finishattempt]';
                const btn = document.querySelector(sel);
                if (!btn) return 'nobtn';
                btn.click();
                return btn.name || 'clicked';
            })()"""
        )
        if clicked == "nobtn":
            return await self.read_page()
        before_qid_js = json.dumps(str(before_qid or ""))
        await self._wait_for_condition(
            f"document.readyState !== 'loading' && "
            f"!location.href.includes('processattempt.php') && ("
            f"location.href !== {json.dumps(before_url)} || "
            f"((document.querySelector('.que') || {{}}).id || '') !== {before_qid_js}) && ("
            f"Boolean(document.querySelector('.que')) || "
            f"location.href.includes('summary.php') || "
            f"location.href.includes('review.php'))",
            wait_seconds=15.0,
        )
        return await self.read_page()

    async def finish_attempt(self) -> dict[str, Any]:
        for _ in range(6):
            url = await self.session.current_url()
            if "review.php" in url or "view.php" in url:
                return {"finished": True, "url": url}
            if "summary.php" in url:
                await self.session.evaluate(
                    """(() => {
                        const f = document.querySelector('form[action*="processattempt.php"]');
                        const sel = 'button[type=submit], input[type=submit]';
                        const btn = f ? f.querySelector(sel) : null;
                        if (btn) { btn.click(); return 'clicked'; }
                        if (f) { f.submit(); return 'submitted'; }
                        return 'noform';
                    })()"""
                )
                modal_sel = (
                    ".modal button[data-action=save], "
                    ".moodle-dialogue-confirm input[type=button], "
                    ".modal-footer .btn-primary"
                )
                await self._wait_for_condition(
                    f"Boolean(document.querySelector({json.dumps(modal_sel)})) || "
                    "!location.href.includes('summary.php')",
                    wait_seconds=6.0,
                )
                # Confirm Moodle's "Submit all and finish" modal if present.
                confirm_sel = (
                    ".modal button[data-action=save], "
                    ".modal-footer .btn-primary, "
                    ".confirmation-buttons input[type=button]"
                )
                await self.session.evaluate(
                    f"""(() => {{
                        const confirm = document.querySelector({json.dumps(confirm_sel)});
                        if (confirm) {{ confirm.click(); return 'confirmed'; }}
                        return 'nomodal';
                    }})()"""
                )
                await self._wait_for_condition(
                    "document.readyState !== 'loading' && "
                    "!location.href.includes('summary.php') && "
                    "!location.href.includes('processattempt.php')",
                    wait_seconds=15.0,
                )
                continue
            await self.next_page()
        return {"finished": True, "url": await self.session.current_url()}

    async def fetch_review_grades(self, quiz_id: str, attempt_id: str | None) -> dict[str, Any]:
        if not attempt_id:
            return {"available": False, "raw_score": None, "max_score": None, "questions": {}}
        cmid_part = f"&cmid={quiz_id}" if quiz_id.isdigit() else ""
        url = f"{self._site}/mod/quiz/review.php?attempt={attempt_id}{cmid_part}&showall=1"
        await self._navigate_checked(url, wait_seconds=10.0)
        html = await self.session.evaluate("document.documentElement.outerHTML")
        return parse_review_html(str(html or ""), attempt_id=attempt_id)

    async def screenshot(self, selector: str | None = None) -> bytes | None:
        return await self.session.screenshot(selector)

    async def session_cookies(self) -> dict[str, str]:
        return await self.session.cookies()

    async def close(self) -> None:
        await self.session.close()
