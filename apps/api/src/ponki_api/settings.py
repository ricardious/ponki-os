"""Runtime settings loaded from the environment (CPython) or the Workers ``env`` binding.

Secrets are held as :class:`pydantic.SecretStr` so they never appear in ``repr``/logs.
Missing or invalid configuration fails closed: authenticated routes answer 500 without
revealing which variable is wrong.
"""

import os
import re
from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from ponki_api.security.tokens import MIN_PEPPER_BYTES

ENV_TOKEN_PEPPER = "PONKI_TOKEN_PEPPER"  # noqa: S105 - variable name, not a secret
ENV_ADMIN_TOKEN_HASH = "PONKI_ADMIN_TOKEN_HASH"  # noqa: S105 - variable name, not a secret
ENV_ADMIN_USER_ID = "PONKI_ADMIN_USER_ID"
ENV_ENABLE_DOCS = "PONKI_ENABLE_DOCS"
ENV_CORS_ORIGINS = "PONKI_CORS_ORIGINS"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TRUE = {"1", "true", "yes", "on"}
_ORIGIN_RE = re.compile(
    r"^(?:https://[A-Za-z0-9.-]+(?::\d{1,5})?|http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)$"
)


def parse_cors_origins(value: object) -> tuple[str, ...]:
    """Parse comma-separated exact CORS origins (never '*'). Invalid items fail closed."""
    if not isinstance(value, str) or not value.strip():
        return ()
    origins: list[str] = []
    for raw in value.split(","):
        origin = raw.strip().rstrip("/")
        if not origin:
            continue
        if not _ORIGIN_RE.fullmatch(origin):
            raise ValueError(f"invalid CORS origin: {origin!r}")
        if origin not in origins:
            origins.append(origin)
    return tuple(origins)


def cors_origins_from_os() -> tuple[str, ...]:
    try:
        return parse_cors_origins(os.environ.get(ENV_CORS_ORIGINS))
    except ValueError:
        return ()


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    token_pepper: SecretStr = Field(description="HMAC key; its UTF-8 bytes are the pepper.")
    admin_token_hash: SecretStr = Field(description="hash_token(admin_token, pepper), hex.")
    admin_user_id: UUID
    # Swagger/OpenAPI only for local development (ADR-0005). Never enable in Cloudflare.
    enable_docs: bool = False
    cors_origins: tuple[str, ...] = ()

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors(cls, value: object) -> tuple[str, ...]:
        if isinstance(value, (list, tuple, set, frozenset)):
            return parse_cors_origins(",".join(str(item) for item in value))
        return parse_cors_origins(value)

    @field_validator("token_pepper")
    @classmethod
    def _pepper_len(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode("utf-8")) < MIN_PEPPER_BYTES:
            raise ValueError(f"pepper must be at least {MIN_PEPPER_BYTES} bytes")
        return value

    @field_validator("admin_token_hash")
    @classmethod
    def _hash_format(cls, value: SecretStr) -> SecretStr:
        if not _HEX64.fullmatch(value.get_secret_value()):
            raise ValueError("admin token hash must be 64 lowercase hex characters")
        return value

    @property
    def pepper_bytes(self) -> bytes:
        return self.token_pepper.get_secret_value().encode("utf-8")

    @classmethod
    def from_lookup(cls, get: Callable[[str], Any]) -> "Settings":
        """Build from a ``name -> value | None`` lookup. Raises ``ValidationError``."""
        return cls(
            token_pepper=get(ENV_TOKEN_PEPPER),
            admin_token_hash=get(ENV_ADMIN_TOKEN_HASH),
            admin_user_id=get(ENV_ADMIN_USER_ID),
            enable_docs=env_flag(get(ENV_ENABLE_DOCS)),
            cors_origins=parse_cors_origins(get(ENV_CORS_ORIGINS)),
        )

    @classmethod
    def from_mapping(cls, env: Mapping[str, str]) -> "Settings":
        return cls.from_lookup(env.get)

    @classmethod
    def from_workers_env(cls, env: object) -> "Settings":
        """Cloudflare ``env`` object: vars and secrets are attributes."""
        return cls.from_lookup(lambda name: _str_or_none(getattr(env, name, None)))


def env_flag(value: object) -> bool:
    return isinstance(value, str) and value.strip().lower() in _TRUE


def docs_enabled_from_os() -> bool:
    return env_flag(os.environ.get(ENV_ENABLE_DOCS))


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)
