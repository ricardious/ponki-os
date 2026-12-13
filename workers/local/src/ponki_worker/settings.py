"""Local configuration: API URL policy, admin token input and worker runtime tuning."""

import os
from dataclasses import dataclass, field
from ipaddress import ip_address

import httpx
from pydantic import SecretStr

from ponki_contracts.auth import Role, token_role
from ponki_contracts.workers import ECO_POLL_INTERVAL_SECONDS, MAX_POLL_INTERVAL_SECONDS
from ponki_worker import __version__
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError

API_URL_ENV = "PONKI_API_URL"
ADMIN_TOKEN_ENV = "PONKI_ADMIN_TOKEN"  # noqa: S105 - variable name, not a secret
ALLOW_INSECURE_HTTP_ENV = "PONKI_ALLOW_INSECURE_HTTP"
DEFAULT_API_URL = "http://127.0.0.1:8000"

_TRUTHY = {"1", "true", "yes", "on"}


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def validate_api_url(url: str, *, allow_insecure_http: bool = False) -> str:
    """Normalise ``url`` and enforce HTTPS.

    Plain HTTP is accepted only for loopback hosts (local development) or when explicitly
    allowed. Userinfo, query strings and fragments are rejected so tokens are never sent
    to an ambiguous origin.
    """
    try:
        parsed = httpx.URL(url.strip())
    except (httpx.InvalidURL, TypeError) as exc:
        raise ConfigurationError(f"invalid API URL: {exc}") from None
    if parsed.scheme not in ("https", "http") or not parsed.host:
        raise ConfigurationError("API URL must be an absolute http(s) URL")
    if parsed.userinfo or parsed.query or parsed.fragment:
        raise ConfigurationError("API URL must not contain credentials, query or fragment")
    if parsed.scheme == "http" and not (_is_loopback(parsed.host) or allow_insecure_http):
        raise ConfigurationError(
            "refusing plain HTTP to a non-loopback host; use HTTPS "
            f"(or set {ALLOW_INSECURE_HTTP_ENV}=1 for a trusted development network)"
        )
    return str(parsed).rstrip("/")


def resolve_api_url(
    explicit: str | None = None,
    *,
    store: CredentialStore | None = None,
    allow_insecure_http: bool = False,
) -> str:
    """Prefer explicit overrides, then the issuing API, then local development."""
    raw = explicit or os.environ.get(API_URL_ENV)
    if not raw:
        creds = (store or CredentialStore()).load()
        raw = creds.api_url if creds is not None else DEFAULT_API_URL
    return validate_api_url(raw, allow_insecure_http=allow_insecure_http)


def parse_admin_token(raw: str) -> SecretStr:
    """Validate an admin token's shape. The server still verifies it."""
    token = raw.strip()
    if token_role(token) is not Role.ADMIN:
        raise ConfigurationError("admin token is malformed (expected pka_...)")
    return SecretStr(token)


def admin_token_from_env() -> SecretStr | None:
    raw = os.environ.get(ADMIN_TOKEN_ENV)
    return parse_admin_token(raw) if raw else None


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    """Runtime tuning for ``ponki worker start``. All durations in seconds."""

    max_concurrency: int = 1
    # Adaptive idle polling: grows exponentially from min to max while the queue is empty.
    poll_min_seconds: float = 5.0
    poll_max_seconds: float = 60.0
    poll_jitter: float = 0.1
    # Eco mode: after this long without work, contact the API only every ``eco_poll_seconds``.
    eco: bool = True
    eco_after_seconds: float = 600.0
    eco_poll_seconds: float = float(ECO_POLL_INTERVAL_SECONDS)
    # How often the local "check now" file is looked at (no network involved).
    wake_check_seconds: float = 2.0
    # Error backoff (network failures, 5xx, 429).
    backoff_base_seconds: float = 1.0
    backoff_max_seconds: float = 60.0
    # Worker liveness heartbeat while active. In eco mode it follows the claim instead.
    worker_heartbeat_seconds: float = 30.0
    # Default per-job execution timeout (handlers may define a shorter one).
    job_timeout_seconds: float = 300.0
    # On shutdown: time running jobs get to finish before being cancelled.
    shutdown_grace_seconds: float = 30.0
    # Timeout for a single HTTP request.
    request_timeout_seconds: float = 10.0
    agent_version: str = field(default=f"ponki-worker/{__version__}")

    def __post_init__(self) -> None:
        if self.max_concurrency < 1:
            raise ConfigurationError("max_concurrency must be >= 1")
        if not 0 < self.poll_min_seconds <= self.poll_max_seconds:
            raise ConfigurationError("poll interval must satisfy 0 < min <= max")
        if self.poll_max_seconds > MAX_POLL_INTERVAL_SECONDS:
            raise ConfigurationError(f"poll_max_seconds must be <= {MAX_POLL_INTERVAL_SECONDS}")
        if not 0 < self.eco_poll_seconds <= ECO_POLL_INTERVAL_SECONDS:
            raise ConfigurationError(
                f"eco_poll_seconds must be in (0, {ECO_POLL_INTERVAL_SECONDS}]"
            )
        if self.eco_after_seconds < 0:
            raise ConfigurationError("eco_after_seconds must be >= 0")
        if not 0 <= self.poll_jitter < 1:
            raise ConfigurationError("poll_jitter must be in [0, 1)")
        if not 0 < self.backoff_base_seconds <= self.backoff_max_seconds:
            raise ConfigurationError("backoff must satisfy 0 < base <= max")
        for name in (
            "worker_heartbeat_seconds",
            "job_timeout_seconds",
            "request_timeout_seconds",
            "wake_check_seconds",
        ):
            if getattr(self, name) <= 0:
                raise ConfigurationError(f"{name} must be positive")
        if self.shutdown_grace_seconds < 0:
            raise ConfigurationError("shutdown_grace_seconds must be >= 0")
