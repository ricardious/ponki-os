"""Moodle Core error taxonomy adapted from MoodleSolver (MIT License)."""

from ponki_contracts.benchmarks import MoodleConnectionStatus
from ponki_worker.errors import PonkiError

# Preserved error codes from MoodleSolver (commit 236f99f1622a17a6315f07e51c26818ad3e0d2b5)
# extended with PonkiOS authorization, deadline, connection state and deferred evaluation errors.
ERRORS: dict[str, str] = {
    "E_LOGIN": "login failed or session expired",
    "E_SESSION_EXPIRED": "Moodle session expired; re-authentication required",
    "E_AUTH_REQUIRED": "Moodle authentication required",
    "E_MANUAL_AUTH_REQUIRED": "manual authentication required (SSO, 2FA, or persistent session)",
    "E_ACCESS_DENIED": "access denied by Moodle permissions or enrolment",
    "E_QUIZ_PASSWORD_REQUIRED": "quiz requires an additional access password",
    "E_NO_TAB": "no usable browser session tab",
    "E_DEAD_TAB": "browser page navigated to invalid quiz URL; resume attempt",
    "E_NO_ATTEMPT": "quiz has no live attempt; start attempt first",
    "E_NO_SUMMARY": "submit could not reach quiz summary page",
    "E_NOTHING_CHECKED": "confirm called without any answer selected",
    "E_NO_MATCH": "option label did not match any available choice",
    "E_NO_INPUT": "text input index out of range",
    "E_NO_OPTION": "select value not found in dropdown options",
    "E_NO_IMG": "image extraction failed",
    "E_OCR": "optional OCR failed or unavailable",
    "E_QUIZ_CLOSED": "quiz unavailable or no attempts remaining",
    "E_UNKNOWN_ACTION": "protocol action not recognized",
    "E_UNAUTHORIZED_TARGET": "Moodle target is not registered or not authorized",
    "E_STALE_QUESTION": "question state changed before submitting answer",
    "E_EARLY_RESULTS_FORBIDDEN": "quiz results cannot be accessed before attempt finishes",
    "E_GRADES_UNAVAILABLE": "Moodle has not published grades for this attempt yet",
    "E_DEADLINE_EXCEEDED": "benchmark deadline exceeded",
    "E_UNSUPPORTED_QUESTION": "question type is not supported",
}


def err(code: str, **kwargs: object) -> dict[str, object]:
    """Structured error payload compatible with MoodleSolver's JSON protocol."""
    payload: dict[str, object] = {"error": ERRORS.get(code, code), "code": code}
    payload.update(kwargs)
    return payload


class MoodleError(PonkiError):
    """Typed Moodle Core error with machine-readable code."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or ERRORS.get(code, code))


class MoodleAuthError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_LOGIN", message)


class MoodleSessionError(MoodleError):
    pass


class MoodleTargetError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_UNAUTHORIZED_TARGET", message)


class MoodleStateMismatchError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_STALE_QUESTION", message)


class MoodleGradesUnavailableError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_GRADES_UNAVAILABLE", message)


class MoodleSessionExpiredError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_SESSION_EXPIRED", message)


class MoodleManualAuthRequiredError(MoodleError):
    def __init__(
        self,
        message: str | None = None,
        *,
        challenge_url: str | None = None,
        reason: str = "manual_auth",
    ) -> None:
        self.challenge_url = challenge_url
        self.reason = reason
        super().__init__("E_MANUAL_AUTH_REQUIRED", message)


class MoodleAccessDeniedError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_ACCESS_DENIED", message)


class MoodleQuizUnavailableError(MoodleError):
    def __init__(self, message: str | None = None) -> None:
        super().__init__("E_QUIZ_CLOSED", message)


class MoodleQuizPasswordRequiredError(MoodleError):
    def __init__(self, message: str | None = None, *, quiz_id: str | None = None) -> None:
        self.quiz_id = quiz_id
        super().__init__("E_QUIZ_PASSWORD_REQUIRED", message)


def connection_status_for_error(exc: MoodleError) -> MoodleConnectionStatus:
    """Map any MoodleError code to its canonical MoodleConnectionStatus."""
    mapping = {
        "E_SESSION_EXPIRED": MoodleConnectionStatus.SESSION_EXPIRED,
        "E_LOGIN": MoodleConnectionStatus.AUTHENTICATION_REQUIRED,
        "E_AUTH_REQUIRED": MoodleConnectionStatus.AUTHENTICATION_REQUIRED,
        "E_QUIZ_PASSWORD_REQUIRED": MoodleConnectionStatus.AUTHENTICATION_REQUIRED,
        "E_MANUAL_AUTH_REQUIRED": MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
        "E_ACCESS_DENIED": MoodleConnectionStatus.ACCESS_DENIED,
        "E_QUIZ_CLOSED": MoodleConnectionStatus.QUIZ_UNAVAILABLE,
        "E_UNAUTHORIZED_TARGET": MoodleConnectionStatus.ACCESS_DENIED,
    }
    return mapping.get(exc.code, MoodleConnectionStatus.DISCONNECTED)
