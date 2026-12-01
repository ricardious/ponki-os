"""Centralised error handling: every non-2xx response uses ``ponki_contracts.errors``."""

import logging
from collections.abc import Sequence
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ponki_api.repositories.errors import LeaseLostError, RepositoryError
from ponki_contracts.auth import AUTH_SCHEME, REQUEST_ID_HEADER
from ponki_contracts.errors import ErrorCode, ErrorDetail, error_response

logger = logging.getLogger("ponki_api")

# Safe, generic messages per code. Repository messages are not forwarded verbatim.
DEFAULT_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.VALIDATION_ERROR: "request validation failed",
    ErrorCode.UNAUTHENTICATED: "authentication required",
    ErrorCode.FORBIDDEN: "not allowed for this credential",
    ErrorCode.NOT_FOUND: "resource not found",
    ErrorCode.CONFLICT: "conflict",
    ErrorCode.IDEMPOTENCY_CONFLICT: "idempotency key reused with a different request",
    ErrorCode.INVALID_TRANSITION: "operation not allowed in the current job state",
    ErrorCode.LEASE_LOST: "lease is no longer valid",
    ErrorCode.PAYLOAD_TOO_LARGE: "request body too large",
    ErrorCode.RATE_LIMITED: "too many requests",
    ErrorCode.INTERNAL_ERROR: "internal error",
    ErrorCode.SERVICE_UNAVAILABLE: "service temporarily unavailable",
}


class ApiError(Exception):
    """Raised by dependencies and services; rendered as the contract error envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str | None = None,
        *,
        details: Sequence[ErrorDetail] = (),
        headers: dict[str, str] | None = None,
    ) -> None:
        self.code = code
        self.message = message or DEFAULT_MESSAGES[code]
        self.details = list(details)
        self.headers = headers or {}
        super().__init__(self.message)


def unauthenticated() -> ApiError:
    # Same message whatever the cause (missing, malformed, unknown, expired, revoked).
    return ApiError(ErrorCode.UNAUTHENTICATED, headers={"WWW-Authenticate": AUTH_SCHEME})


def request_id_of(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def render_error(
    request: Request,
    code: ErrorCode,
    message: str | None = None,
    *,
    details: Sequence[ErrorDetail] = (),
    headers: dict[str, str] | None = None,
    status_code: int | None = None,
) -> JSONResponse:
    request_id = request_id_of(request)
    status, body = error_response(
        code, message or DEFAULT_MESSAGES[code], request_id=request_id, details=list(details)
    )
    out_headers = dict(headers or {})
    if request_id:
        out_headers[REQUEST_ID_HEADER] = request_id
    return JSONResponse(body, status_code=status_code or status, headers=out_headers)


def _api_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ApiError)  # noqa: S101 - registered for ApiError only
    return render_error(request, exc.code, exc.message, details=exc.details, headers=exc.headers)


def _repository_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RepositoryError)  # noqa: S101 - registered for RepositoryError only
    details: list[ErrorDetail] = []
    if isinstance(exc, LeaseLostError):
        details.append(ErrorDetail(reason=exc.reason.value))
    if exc.code is ErrorCode.INTERNAL_ERROR:
        logger.error(
            "repository error request_id=%s type=%s", request_id_of(request), type(exc).__name__
        )
    return render_error(request, exc.code, details=details)


def _validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    return render_error(
        request, ErrorCode.VALIDATION_ERROR, details=validation_details(exc.errors())
    )


def validation_details(errors: Sequence[Any], *, prefix: str = "") -> list[ErrorDetail]:
    """Convert Pydantic errors without echoing the offending input back."""
    details = []
    for err in errors[:20]:
        loc = [part for part in prefix.split(".") if part]
        loc += [str(part) for part in err.get("loc", ())]
        details.append(
            ErrorDetail(
                field=".".join(loc) or None,
                reason=str(err.get("type", "invalid")),
                message=str(err.get("msg", ""))[:300] or None,
            )
        )
    return details


def _http_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    if exc.status_code == 405:
        return render_error(request, ErrorCode.NOT_FOUND, "method not allowed", status_code=405)
    if exc.status_code == 404:
        return render_error(request, ErrorCode.NOT_FOUND)
    if exc.status_code == 413:
        return render_error(request, ErrorCode.PAYLOAD_TOO_LARGE)
    if exc.status_code in (401, 403):
        return render_error(
            request,
            ErrorCode.UNAUTHENTICATED if exc.status_code == 401 else ErrorCode.FORBIDDEN,
        )
    code = ErrorCode.INTERNAL_ERROR if exc.status_code >= 500 else ErrorCode.VALIDATION_ERROR
    return render_error(request, code, status_code=exc.status_code)


def _unhandled(request: Request, exc: Exception) -> JSONResponse:
    # Type only: exception messages may include data we must not log (tokens, payloads).
    logger.error(
        "unhandled error request_id=%s path=%s type=%s",
        request_id_of(request),
        request.url.path,
        type(exc).__name__,
    )
    return render_error(request, ErrorCode.INTERNAL_ERROR)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RepositoryError, _repository_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(Exception, _unhandled)
