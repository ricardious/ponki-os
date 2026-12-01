"""Client-side error taxonomy.

Every failure talking to the API is mapped to one of these exceptions so the worker loops
can decide, without inspecting HTTP details, whether to retry, stop a job or shut down.
Messages never contain tokens: they come from the server's sanitised error envelope.
"""

from ponki_contracts.errors import ErrorCode, LeaseLostReason


class PonkiError(Exception):
    """Base class for every error raised by the local worker package."""


class ConfigurationError(PonkiError):
    """Invalid local configuration (URL, credentials file, token format...)."""


class ApiUnavailableError(PonkiError):
    """Network-level failure: DNS, connection refused/reset, TLS or request timeout."""

    retryable = True


class ProtocolError(PonkiError):
    """The API answered with something that does not match the shared contracts."""

    retryable = True


class ApiError(PonkiError):
    """Non-2xx response carrying the contract error envelope."""

    def __init__(
        self,
        *,
        status_code: int,
        code: ErrorCode | str,
        message: str,
        request_id: str | None = None,
        reason: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id
        self.reason = reason
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        """Transient server-side conditions worth retrying with backoff."""
        return self.status_code >= 500 or self.status_code == 429

    @property
    def is_auth_failure(self) -> bool:
        """The credential is missing, revoked, expired or lacks the required role."""
        return self.status_code in (401, 403)


class LeaseLostError(ApiError):
    """409 ``LEASE_LOST``: the job no longer belongs to this worker under this lease."""

    @property
    def lease_reason(self) -> LeaseLostReason | None:
        try:
            return LeaseLostReason(self.reason) if self.reason else None
        except ValueError:
            return None

    @property
    def cancelled(self) -> bool:
        return self.lease_reason is LeaseLostReason.CANCELLED


class UnsupportedClaimedJobError(PonkiError):
    """The server leased a job whose type this worker cannot even parse.

    The job is reported back as failed (never executed); ``lease_token`` is kept only in
    memory to make that single report.
    """

    def __init__(self, *, job_id: object, job_type: str, lease_token: object) -> None:
        super().__init__(f"unsupported job type {job_type!r}")
        self.job_id = job_id
        self.job_type = job_type
        self.lease_token = lease_token


def is_retryable(exc: BaseException) -> bool:
    return bool(getattr(exc, "retryable", False))
