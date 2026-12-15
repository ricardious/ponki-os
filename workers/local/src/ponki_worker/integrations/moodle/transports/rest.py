"""HTTPX connection-pooled REST/HTML transport for authorized lab Moodle instances.

Supports both standard Moodle HTML lab endpoints (``login/index.php``,
``mod/quiz/view.php``, ``startattempt.php``, ``attempt.php``, ``processattempt.php``,
``review.php``) and lightweight JSON lab harnesses, with TLS verification and
strict target host allowlisting.
"""

import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from ponki_contracts.moodle_url import LOCAL_HTTP_HOSTS, is_blocked_ssrf_ip
from ponki_contracts.quizzes import MoodleAuthMode, QuestionType, QuizQuestionRecord
from ponki_worker.integrations.moodle.auth import detect_auth_challenge, detect_ws_error
from ponki_worker.integrations.moodle.errors import (
    MoodleAccessDeniedError,
    MoodleAuthError,
    MoodleError,
    MoodleManualAuthRequiredError,
    MoodleQuizPasswordRequiredError,
    MoodleQuizUnavailableError,
    MoodleSessionExpiredError,
)
from ponki_worker.integrations.moodle.parser import (
    parse_quiz_html,
    parse_remaining_ms,
    parse_review_html,
)
from ponki_worker.integrations.moodle.session import MoodleLabTarget
from ponki_worker.integrations.moodle.transports.base import QuizInfo, QuizPageState


class MoodleRestTransport:
    """Fast HTTPX-based Moodle lab transport with connection pooling."""

    def __init__(
        self,
        target: MoodleLabTarget,
        *,
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.target = target
        self._site = target.base_url.rstrip("/")
        self._site_scheme = urlparse(self._site).scheme.lower()
        self._allowed_hosts = target.effective_allowed_hosts()
        self._client = httpx.AsyncClient(
            base_url=self._site,
            cookies=dict(target.cookies),
            timeout=timeout_seconds,
            follow_redirects=False,
            verify=True,
            transport=transport,
        )
        self._attempt_id: str | None = None
        self._quiz_id: str | None = None
        self._current_page: int = 0
        self._current_url: str = self._site
        self._current_html: str = ""
        self._sesskey: str = ""
        self._pending_form_data: dict[str, str] = {}

    def _check_url(self, url: str) -> None:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https"):
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"disallowed URL scheme {scheme!r}")
        if parsed.username or parsed.password:
            raise MoodleError("E_UNAUTHORIZED_TARGET", "embedded credentials in URL are blocked")
        host = (parsed.hostname or "").lower()
        if not host or host not in self._allowed_hosts:
            raise MoodleError("E_UNAUTHORIZED_TARGET", f"blocked redirect/request to {host!r}")
        if scheme == "http" and host not in LOCAL_HTTP_HOSTS:
            raise MoodleError(
                "E_UNAUTHORIZED_TARGET", f"plain HTTP blocked for non-local host {host!r}"
            )
        if self._site_scheme == "https" and scheme != "https":
            raise MoodleError("E_UNAUTHORIZED_TARGET", "HTTPS downgrade redirect blocked")
        if host not in LOCAL_HTTP_HOSTS:
            if is_blocked_ssrf_ip(host, allow_local=False):
                raise MoodleError("E_UNAUTHORIZED_TARGET", f"SSRF blocked private IP {host!r}")
            try:
                infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80))
                for info in infos:
                    if is_blocked_ssrf_ip(str(info[4][0]), allow_local=False):
                        raise MoodleError(
                            "E_UNAUTHORIZED_TARGET",
                            f"SSRF blocked host {host!r} resolving to private IP",
                        )
            except OSError:
                pass

    async def _request(
        self,
        method: str,
        path_or_url: str,
        *,
        _allow_relogin: bool = True,
        **kwargs: Any,
    ) -> httpx.Response:
        current = (
            urljoin(f"{self._site}/", path_or_url.lstrip("/"))
            if not path_or_url.startswith(("http://", "https://"))
            else path_or_url
        )
        cur_method = method.upper()
        req_kwargs = dict(kwargs)
        resp: httpx.Response | None = None
        for _ in range(6):
            self._check_url(current)
            resp = await self._client.request(cur_method, current, **req_kwargs)
            if resp.status_code in (301, 302, 303, 307, 308):
                if self.target.academic_user_id is not None and "wstoken" in req_kwargs.get(
                    "data", {}
                ):
                    raise MoodleAccessDeniedError(
                        "Moodle redirigió la verificación de la sesión académica"
                    )
                loc = resp.headers.get("location")
                if not loc:
                    raise MoodleError("E_UNAUTHORIZED_TARGET", "redirect missing Location header")
                next_url = urljoin(current, loc)
                self._check_url(next_url)
                if resp.status_code in (301, 302, 303):
                    cur_method = "GET"
                    req_kwargs.pop("data", None)
                    req_kwargs.pop("json", None)
                current = next_url
                continue
            break
        else:
            raise MoodleError("E_UNAUTHORIZED_TARGET", "too many redirects on Moodle target")
        if resp is None:
            raise MoodleError("E_NO_TAB", f"no response for {path_or_url}")
        self._check_url(str(resp.url))

        # Detect HTTP 403 / SSO / 2FA / CAPTCHA / session expiration cleanly.
        if resp.status_code == 403:
            raise MoodleAccessDeniedError(f"Moodle denied access (HTTP 403) on {path_or_url}")
        if "login/index.php" not in path_or_url and "webservice/rest/server.php" not in path_or_url:
            challenge = detect_auth_challenge(
                str(resp.url), resp.text, status_code=resp.status_code
            )
            if challenge is not None:
                if challenge.error_code == "E_MANUAL_AUTH_REQUIRED":
                    raise MoodleManualAuthRequiredError(
                        challenge.reason,
                        challenge_url=challenge.challenge_url,
                    )
                if challenge.error_code == "E_ACCESS_DENIED":
                    raise MoodleAccessDeniedError(challenge.reason)
                if challenge.error_code == "E_SESSION_EXPIRED":
                    if (
                        _allow_relogin
                        and self.target.auth_mode is MoodleAuthMode.CREDENTIALS
                        and self.target.username
                        and self.target.password
                    ):
                        await self._login_with_credentials()
                        return await self._request(
                            method, path_or_url, _allow_relogin=False, **kwargs
                        )
                    if self.target.auth_mode is MoodleAuthMode.PERSISTENT_SESSION:
                        raise MoodleManualAuthRequiredError(
                            "La sesión persistente expiró; inicia sesión manualmente en la PC",
                            challenge_url=str(resp.url),
                            reason="session_expired",
                        )
                    raise MoodleSessionExpiredError(challenge.reason)
        if resp.status_code >= 400:
            raise MoodleError("E_NO_TAB", f"Moodle lab HTTP {resp.status_code} on {path_or_url}")
        return resp

    async def _login_with_credentials(self) -> None:
        if not (self.target.username and self.target.password):
            raise MoodleAuthError("no local credentials configured for Moodle target")
        resp = await self._request("GET", "/login/index.php", _allow_relogin=False)
        pre_challenge = detect_auth_challenge(
            str(resp.url), resp.text, status_code=resp.status_code
        )
        if pre_challenge and pre_challenge.error_code == "E_MANUAL_AUTH_REQUIRED":
            raise MoodleManualAuthRequiredError(
                pre_challenge.reason, challenge_url=pre_challenge.challenge_url
            )
        soup = BeautifulSoup(resp.text, "html.parser")
        token_el = soup.select_one("input[name=logintoken]")
        form_data: dict[str, str] = {
            "username": self.target.username,
            "password": self.target.password.get_secret_value(),
        }
        if token_el and token_el.get("value"):
            form_data["logintoken"] = str(token_el["value"])
        post = await self._request("POST", "/login/index.php", data=form_data, _allow_relogin=False)
        post_challenge = detect_auth_challenge(
            str(post.url), post.text, status_code=post.status_code
        )
        if post_challenge and post_challenge.error_code == "E_MANUAL_AUTH_REQUIRED":
            raise MoodleManualAuthRequiredError(
                post_challenge.reason, challenge_url=post_challenge.challenge_url
            )
        if "login/index.php" in str(post.url) and "loginerrors" in post.text:
            raise MoodleAuthError("Moodle login rejected credentials")
        m_sk = re.search(r'"sesskey"\s*:\s*"([^"]+)"|name="sesskey"\s+value="([^"]+)"', post.text)
        if m_sk:
            self._sesskey = m_sk.group(1) or m_sk.group(2) or ""

    async def _verify_api_token(self) -> dict[str, Any]:
        """Validate ``api_token`` via official Moodle Web Services POST (never token in URL)."""
        if self.target.rest_token is None:
            raise MoodleAuthError("api_token connection is missing a local token")
        resp = await self._request(
            "POST",
            "/webservice/rest/server.php",
            _allow_relogin=False,
            data={
                "wstoken": self.target.rest_token.get_secret_value(),
                "wsfunction": "core_webservice_get_site_info",
                "moodlewsrestformat": "json",
            },
        )
        try:
            body = resp.json()
        except ValueError as exc:
            raise MoodleAuthError("Moodle Web Service returned non-JSON response") from exc
        ws_err = detect_ws_error(body)
        if ws_err is not None:
            if ws_err.error_code == "E_SESSION_EXPIRED":
                raise MoodleSessionExpiredError(ws_err.reason)
            if ws_err.error_code == "E_ACCESS_DENIED":
                raise MoodleAccessDeniedError(ws_err.reason)
            raise MoodleAuthError(ws_err.reason)
        if self.target.academic_user_id is not None and (
            not isinstance(body, dict) or body.get("userid") != self.target.academic_user_id
        ):
            raise MoodleAccessDeniedError("Moodle no confirmó la cuenta académica vinculada")
        return {"authenticated": True, "relogin": False, "auth_mode": "api_token"}

    async def authenticate(self) -> dict[str, Any]:
        if self.target.auth_mode is MoodleAuthMode.API_TOKEN:
            return await self._verify_api_token()
        if self.target.rest_token is not None:
            self._client.headers["Authorization"] = (
                f"Bearer {self.target.rest_token.get_secret_value()}"
            )
        if self.target.cookies or self._client.cookies:
            return {"authenticated": True, "relogin": False}
        if self.target.auth_mode is MoodleAuthMode.PERSISTENT_SESSION:
            if self.target.username and self.target.password:
                await self._login_with_credentials()
                return {"authenticated": True, "relogin": True}
            raise MoodleManualAuthRequiredError(
                "No hay sesión persistente activa; autentica manualmente en el navegador local",
                challenge_url=f"{self._site}/login/index.php",
            )
        if not (self.target.username and self.target.password):
            # Lab instances with pre-authorized token or local mock auth.
            return {"authenticated": True, "relogin": False}

        await self._login_with_credentials()
        return {"authenticated": True, "relogin": True}

    async def get_quiz_info(self, quiz_id: str) -> QuizInfo:
        self._quiz_id = quiz_id
        resp = await self._request("GET", f"/mod/quiz/view.php?id={quiz_id}")
        soup = BeautifulSoup(resp.text, "html.parser")
        sk = soup.select_one("input[name=sesskey]")
        if sk and sk.get("value"):
            self._sesskey = str(sk["value"])
        title_el = soup.select_one("h1, h2")
        text = soup.get_text(" ")
        m_att = re.search(r"attempt=(\d+)", resp.text)
        return QuizInfo(
            quiz_id=quiz_id,
            title=title_el.get_text(" ", strip=True) if title_el else f"Quiz {quiz_id}",
            available="not currently available" not in text.casefold(),
            can_start=bool(soup.select_one("form[action*='startattempt']")),
            can_continue=bool(re.search(r"continue|continuar|reanudar", text, re.IGNORECASE)),
            attempt_id=m_att.group(1) if m_att else None,
            time_limit_ms=parse_remaining_ms(text),
        )

    async def start_or_resume_attempt(
        self,
        quiz_id: str,
        *,
        attempt_id: str | None = None,
        start_page: int | None = None,
    ) -> str:
        self._quiz_id = quiz_id
        cmid_part = f"&cmid={quiz_id}" if quiz_id.isdigit() else ""
        # 1. Explicit existing attempt from a Moodle attempt/summary URL.
        if attempt_id:
            page_num = start_page if start_page is not None else 0
            resp = await self._request(
                "GET",
                f"/mod/quiz/attempt.php?attempt={attempt_id}{cmid_part}&page={page_num}",
            )
            self._current_url = str(resp.url)
            self._current_html = resp.text
            self._attempt_id = attempt_id
            m_page = re.search(r"page=(\d+)", self._current_url)
            self._current_page = int(m_page.group(1)) if m_page else page_num
            self._extract_hidden_fields(resp.text)
            return self._attempt_id

        # 2. Check quiz view: resume an active open attempt if present, else start a new one.
        info = await self.get_quiz_info(quiz_id)
        if not info.available and not info.can_continue and not info.can_start:
            raise MoodleQuizUnavailableError(f"quiz {quiz_id} is not currently available")
        if info.can_continue and info.attempt_id and not info.can_start:
            page_num = start_page if start_page is not None else 0
            resp = await self._request(
                "GET",
                f"/mod/quiz/attempt.php?attempt={info.attempt_id}{cmid_part}&page={page_num}",
            )
            self._current_url = str(resp.url)
            self._current_html = resp.text
            self._attempt_id = info.attempt_id
            m_page = re.search(r"page=(\d+)", self._current_url)
            self._current_page = int(m_page.group(1)) if m_page else page_num
            self._extract_hidden_fields(resp.text)
            return self._attempt_id

        start_data: dict[str, str] = {"cmid": quiz_id, "sesskey": self._sesskey}
        quiz_pwd = self.target.quiz_password_for(quiz_id)
        if quiz_pwd is not None:
            start_data["quizpassword"] = quiz_pwd
        resp = await self._request(
            "POST",
            "/mod/quiz/startattempt.php",
            data=start_data,
        )
        # Handle Moodle additional quiz password prompt when returned on startattempt.php.
        post_challenge = detect_auth_challenge(str(resp.url), resp.text)
        if post_challenge and post_challenge.error_code == "E_QUIZ_PASSWORD_REQUIRED":
            if quiz_pwd is None:
                raise MoodleQuizPasswordRequiredError(
                    f"El cuestionario {quiz_id} requiere contraseña adicional; guárdala con "
                    f"`ponki quiz targets quiz-password {self.target.slug} {quiz_id}`",
                    quiz_id=quiz_id,
                )
            self._extract_hidden_fields(resp.text)
            resp = await self._request(
                "POST",
                "/mod/quiz/startattempt.php",
                data={
                    **self._pending_form_data,
                    "cmid": quiz_id,
                    "sesskey": self._sesskey,
                    "quizpassword": quiz_pwd,
                },
            )
            retry_challenge = detect_auth_challenge(str(resp.url), resp.text)
            if retry_challenge and retry_challenge.error_code == "E_QUIZ_PASSWORD_REQUIRED":
                raise MoodleQuizPasswordRequiredError(
                    f"La contraseña guardada para el cuestionario {quiz_id} fue rechazada",
                    quiz_id=quiz_id,
                )
        if post_challenge and post_challenge.error_code == "E_QUIZ_CLOSED":
            raise MoodleQuizUnavailableError(post_challenge.reason)
        self._current_url = str(resp.url)
        self._current_html = resp.text
        m_att = re.search(r"attempt=(\d+)", self._current_url) or re.search(
            r"attempt=(\d+)", resp.text
        )
        self._attempt_id = m_att.group(1) if m_att else (info.attempt_id or f"att-{quiz_id}")
        m_page = re.search(r"page=(\d+)", self._current_url)
        self._current_page = int(m_page.group(1)) if m_page else 0
        self._extract_hidden_fields(resp.text)
        return self._attempt_id

    def _extract_hidden_fields(self, html: str) -> None:
        soup = BeautifulSoup(html, "html.parser")
        self._pending_form_data = {}
        form = soup.select_one("form#responseform, form[action*='processattempt']") or soup.find(
            "form"
        )
        if form:
            for hidden in form.select("input[type=hidden]"):
                name = str(hidden.get("name") or "")
                if name:
                    self._pending_form_data[name] = str(hidden.get("value") or "")
            if "sesskey" in self._pending_form_data:
                self._sesskey = self._pending_form_data["sesskey"]

    async def read_page(self) -> QuizPageState:
        if not self._current_html:
            if not self._attempt_id or not self._quiz_id:
                raise MoodleError("E_NO_ATTEMPT", "no active Moodle attempt")
            resp = await self._request(
                "GET",
                f"/mod/quiz/attempt.php?attempt={self._attempt_id}&cmid={self._quiz_id}&page={self._current_page}",
            )
            self._current_url = str(resp.url)
            self._current_html = resp.text
            self._extract_hidden_fields(resp.text)

        is_summary = "summary.php" in self._current_url
        is_finished = "review.php" in self._current_url
        questions = (
            []
            if is_summary or is_finished
            else parse_quiz_html(
                self._current_html,
                base_url=self._site,
                attempt_id=self._attempt_id,
                page=self._current_page,
            )
        )
        soup = BeautifulSoup(self._current_html, "html.parser")
        has_next = bool(
            soup.select_one(
                "input[name=next], button[name=next], "
                "input[name=finishattempt], button[name=finishattempt]"
            )
        )
        has_prev = bool(soup.select_one("input[name=previous], button[name=previous]"))
        remaining_ms = (
            questions[0].remaining_ms if questions else parse_remaining_ms(soup.get_text(" "))
        )
        return QuizPageState(
            url=self._current_url,
            attempt_id=self._attempt_id,
            page=self._current_page,
            questions=questions,
            remaining_ms=remaining_ms,
            is_summary=is_summary,
            is_finished=is_finished,
            has_next=has_next,
            has_prev=has_prev,
            is_sequential=False,
        )

    async def apply_answer(
        self,
        question: QuizQuestionRecord,
        *,
        selected: list[int],
        text: str | None,
        fields: dict[str, str],
    ) -> dict[str, Any]:
        opt_inputs = question.metadata.get("option_inputs") or []
        if question.question_type in (
            QuestionType.SINGLE_CHOICE,
            QuestionType.TRUE_FALSE,
        ):
            if not selected:
                return {"ok": False, "reason": "empty_selection"}
            idx = selected[0]
            if not (0 <= idx < len(opt_inputs)):
                return {"ok": False, "reason": "option_out_of_range"}
            meta = opt_inputs[idx]
            if meta.get("input_name"):
                self._pending_form_data[str(meta["input_name"])] = str(meta.get("input_value", idx))
            return {"ok": True, "applied": 1}

        if question.question_type is QuestionType.MULTIPLE_CHOICE:
            applied = 0
            for idx in selected:
                if 0 <= idx < len(opt_inputs):
                    meta = opt_inputs[idx]
                    if meta.get("input_name"):
                        self._pending_form_data[str(meta["input_name"])] = str(
                            meta.get("input_value") or "1"
                        )
                        applied += 1
            return {"ok": applied > 0, "applied": applied}

        if question.question_type in (QuestionType.TEXT, QuestionType.NUMERIC):
            text_inputs = question.metadata.get("text_inputs") or []
            if not text_inputs or text is None:
                return {"ok": False, "reason": "no_input"}
            self._pending_form_data[str(text_inputs[0]["name"])] = text
            return {"ok": True, "applied": 1}

        if question.question_type in (QuestionType.SELECT, QuestionType.MATCHING):
            selects = question.metadata.get("selects") or []
            applied = 0
            for idx, sel in enumerate(selects):
                name = str(sel.get("name") or "")
                prompt = str(sel.get("prompt") or "")
                desired = (
                    fields.get(name)
                    or fields.get(prompt)
                    or fields.get(str(idx))
                    or fields.get(f"field_{idx}")
                )
                if desired is None:
                    continue
                for opt in sel.get("options") or []:
                    if opt["value"] == desired or opt["label"].casefold() == desired.casefold():
                        self._pending_form_data[name] = str(opt["value"])
                        applied += 1
                        break
            return {"ok": applied > 0, "applied": applied}

        return {"ok": False, "reason": "unsupported"}

    async def next_page(self) -> QuizPageState:
        data = {
            **self._pending_form_data,
            "attempt": self._attempt_id or "",
            "thispage": str(self._current_page),
            "nextpage": str(self._current_page + 1),
            "sesskey": self._sesskey,
            "next": "Next page",
        }
        resp = await self._request("POST", "/mod/quiz/processattempt.php", data=data)
        self._current_url = str(resp.url)
        self._current_html = resp.text
        m_page = re.search(r"page=(\d+)", self._current_url)
        self._current_page = int(m_page.group(1)) if m_page else self._current_page + 1
        self._extract_hidden_fields(resp.text)
        return await self.read_page()

    async def finish_attempt(self) -> dict[str, Any]:
        data = {
            **self._pending_form_data,
            "attempt": self._attempt_id or "",
            "finishattempt": "1",
            "sesskey": self._sesskey,
        }
        resp = await self._request("POST", "/mod/quiz/processattempt.php", data=data)
        self._current_url = str(resp.url)
        self._current_html = resp.text
        return {"finished": True, "url": self._current_url, "attempt_id": self._attempt_id}

    async def fetch_review_grades(self, quiz_id: str, attempt_id: str | None) -> dict[str, Any]:
        if not attempt_id:
            return {"available": False, "raw_score": None, "max_score": None, "questions": {}}
        cmid_part = f"&cmid={quiz_id}" if quiz_id.isdigit() else ""
        resp = await self._request(
            "GET", f"/mod/quiz/review.php?attempt={attempt_id}{cmid_part}&showall=1"
        )
        return parse_review_html(resp.text, attempt_id=attempt_id)

    async def screenshot(self, selector: str | None = None) -> bytes | None:
        return None

    async def session_cookies(self) -> dict[str, str]:
        return dict(self._client.cookies)

    async def close(self) -> None:
        await self._client.aclose()
