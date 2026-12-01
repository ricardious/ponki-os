"""Uniform error envelope returned by every non-2xx API response.

Wire shape::

    {"error": {"code": "LEASE_LOST", "message": "...", "request_id": "...", "details": [...]}}
"""

from enum import StrEnum
from typing import Any

from pydantic import Field

from ponki_contracts.common import ResponseModel


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    LEASE_LOST = "LEASE_LOST"
    PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
    RATE_LIMITED = "RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"


ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.VALIDATION_ERROR: 422,
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.CONFLICT: 409,
    ErrorCode.IDEMPOTENCY_CONFLICT: 409,
    ErrorCode.INVALID_TRANSITION: 409,
    ErrorCode.LEASE_LOST: 409,
    ErrorCode.PAYLOAD_TOO_LARGE: 413,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.SERVICE_UNAVAILABLE: 503,
}


class LeaseLostReason(StrEnum):
    """Why a lease-bound worker call was rejected. Sent in ``details[0].reason``."""

    EXPIRED = "expired"  # lease_expires_at <= now()
    SUPERSEDED = "superseded"  # job was reclaimed with a newer lease token
    CANCELLED = "cancelled"  # admin cancelled the job
    FINISHED = "finished"  # job already terminal under a different lease/outcome
    NOT_OWNER = "not_owner"  # token belongs to another worker, or job unknown to this worker


class ErrorDetail(ResponseModel):
    field: str | None = Field(default=None, description="Dotted path of the offending input.")
    reason: str = Field(description="Machine-readable sub-reason, e.g. a LeaseLostReason.")
    message: str | None = None


class ErrorBody(ResponseModel):
    code: ErrorCode
    message: str = Field(description="Human-readable, safe to display; never contains secrets.")
    request_id: str | None = None
    details: list[ErrorDetail] = Field(default_factory=list)


class ErrorResponse(ResponseModel):
    error: ErrorBody


def error_response(
    code: ErrorCode,
    message: str,
    *,
    request_id: str | None = None,
    details: list[ErrorDetail] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Build ``(http_status, json_body)`` for an error. Used by the API and by test doubles."""
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, request_id=request_id, details=details or [])
    )
    return ERROR_HTTP_STATUS[code], body.model_dump(mode="json")
