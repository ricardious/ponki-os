"""OpenAPI error documentation shared by the route modules."""

from typing import Any

from ponki_contracts.errors import ErrorResponse

_DESCRIPTIONS = {
    401: "UNAUTHENTICATED — missing, malformed, unknown, expired or revoked token.",
    403: "FORBIDDEN — valid credential with the wrong role (or another worker's id).",
    404: "NOT_FOUND — unknown resource or owned by another user.",
    409: "IDEMPOTENCY_CONFLICT, INVALID_TRANSITION or LEASE_LOST (details[0].reason).",
    413: "PAYLOAD_TOO_LARGE — body above 64 KiB.",
    422: "VALIDATION_ERROR — invalid body, query or path parameter.",
    503: "SERVICE_UNAVAILABLE — PostgreSQL unavailable.",
}


def errors(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {s: {"model": ErrorResponse, "description": _DESCRIPTIONS[s]} for s in statuses}


AUTHED = (401, 403, 422, 503)
