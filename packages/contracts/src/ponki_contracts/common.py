"""Base models and primitive types shared by every contract."""

from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

API_VERSION = "v1"
API_PREFIX = f"/api/{API_VERSION}"
CONTRACTS_VERSION = "0.1.1"
# Requests above this size are rejected with PAYLOAD_TOO_LARGE (413).
MAX_REQUEST_BODY_BYTES = 64 * 1024

# Timestamps on the wire are always timezone-aware (RFC 3339). Naive datetimes are rejected.
UtcDateTime = AwareDatetime

# Opaque, client-chosen key. Scoped per user on the server.
IdempotencyKey = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:\-]+$")]

# Machine-readable identifiers (error codes, names). Lowercase snake/kebab style.
Slug = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_\-]*$")]


class RequestModel(BaseModel):
    """Inbound payloads: strict, unknown fields rejected, immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class ResponseModel(BaseModel):
    """Outbound payloads: unknown fields ignored so older clients tolerate additive changes."""

    model_config = ConfigDict(extra="ignore", frozen=True)
