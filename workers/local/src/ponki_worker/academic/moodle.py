"""Minimal Moodle REST client. Read-only by construction: see ``READ_FUNCTIONS``."""

import asyncio
import contextlib
import json
from pathlib import Path
from types import TracebackType
from typing import Any, Self

import httpx
from pydantic import SecretStr

from ponki_worker.errors import PonkiError

DEFAULT_SITE = "https://uedi.ingenieria.usac.edu.gt/campus"
# Checked against Moodle 4.5: all declared 'read' and part of the official mobile service.
READ_FUNCTIONS = frozenset(
    {
        "core_webservice_get_site_info",
        "core_enrol_get_users_courses",
        "core_course_get_contents",
        "core_calendar_get_action_events_by_timesort",
        "mod_assign_get_assignments",
        "mod_assign_get_submission_status",
        "mod_quiz_get_quizzes_by_courses",
        "mod_quiz_get_user_attempts",
        "gradereport_user_get_grade_items",
    }
)
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_FILE_BYTES = 200 * 1024 * 1024
PAUSE_SECONDS = 0.2  # be gentle with a university server


class MoodleError(PonkiError):
    """Moodle refused or failed one call. Only its error code is kept."""


class MoodleUnavailableError(MoodleError):
    """Network or server failure: continuing would only add load."""


class MoodleSessionError(MoodleError):
    """The token expired or was revoked: the owner must log in again."""


class MoodleClient:
    """Can only read. Writing needs ``MoodleWriter``, used by the submit command alone."""

    allowed: frozenset[str] = READ_FUNCTIONS

    def __init__(
        self,
        site: str,
        token: SecretStr,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        pause: float | None = None,
    ) -> None:
        self._site = site
        self._token = token
        self._pause = PAUSE_SECONDS if pause is None else pause
        # No redirects: the token travels in the body and must reach only this site.
        self._http = httpx.AsyncClient(timeout=60, transport=transport, follow_redirects=False)

    @property
    def site(self) -> str:
        return self._site

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def call(self, function: str, **params: int | str) -> Any:
        if function not in self.allowed:
            raise ValueError(f"{function} is not an allowed function")
        data = {
            "wstoken": self._token.get_secret_value(),
            "wsfunction": function,
            "moodlewsrestformat": "json",
        } | {key: str(value) for key, value in params.items()}
        return await self._post("webservice/rest/server.php", function, data)

    async def _post(
        self,
        path: str,
        label: str,
        data: dict[str, str],
        files: list[tuple[str, tuple[str, bytes]]] | None = None,
    ) -> Any:
        body = bytearray()
        await asyncio.sleep(self._pause)
        try:
            url = f"{self._site}/{path}"
            async with self._http.stream("POST", url, data=data, files=files) as response:
                _check_status(response)
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise MoodleError(f"{label}: response too large")
        except httpx.HTTPError as exc:
            raise MoodleUnavailableError(f"Moodle unreachable: {type(exc).__name__}") from None
        try:
            result = json.loads(body)
        except ValueError:
            raise MoodleError(f"{label}: response is not JSON") from None
        _raise_for_error(result, label)
        return result

    def is_site_file(self, url: str) -> bool:
        prefix = f"{self._site}/webservice/pluginfile.php"
        return url.startswith((f"{prefix}/", f"{prefix}?"))

    async def download(self, url: str, destination: Path, *, expected_size: int) -> int:
        """Save one course file. ``destination`` appears only when the copy is complete."""
        if not self.is_site_file(url):
            raise MoodleError("file is not hosted by this Moodle")
        if expected_size > MAX_FILE_BYTES:
            raise MoodleError("file too large")
        part = destination.with_name(destination.name[:200] + ".part")
        size = 0
        await asyncio.sleep(self._pause)
        try:
            # POST keeps the token out of the URL, hence out of access logs.
            token = {"token": self._token.get_secret_value()}
            async with self._http.stream("POST", url, data=token) as response:
                _check_status(response)
                with part.open("wb") as fh:
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise MoodleError("file too large")
                        fh.write(chunk)
            if size < 64 * 1024:  # Moodle reports failures as a small JSON with status 200
                with contextlib.suppress(ValueError):
                    _raise_for_error(json.loads(part.read_bytes()), "download")
            if expected_size and size != expected_size:
                raise MoodleError(f"incomplete file: {size} of {expected_size} bytes")
            part.chmod(0o600)
            part.replace(destination)
        except httpx.HTTPError as exc:
            raise MoodleUnavailableError(f"Moodle unreachable: {type(exc).__name__}") from None
        finally:
            part.unlink(missing_ok=True)
        return size


def _check_status(response: httpx.Response) -> None:
    if response.status_code == 429 or response.status_code >= 500:
        raise MoodleUnavailableError(f"Moodle answered HTTP {response.status_code}")
    if response.status_code != 200:
        raise MoodleError(f"Moodle answered HTTP {response.status_code}")


def _raise_for_error(result: Any, function: str) -> None:
    if not isinstance(result, dict) or "errorcode" not in result:
        return
    # ``message``/``debuginfo`` may carry private data; the code is enough.
    code = "".join(c for c in str(result["errorcode"]) if c.isalnum() or c in "_-")[:60]
    if code == "invalidtoken":
        raise MoodleSessionError("the Moodle session expired; run: ponki academic login")
    raise MoodleError(f"{function}: {code}")
