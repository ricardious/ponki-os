"""Opaque bearer tokens: generation and keyed hashing (ADR-0005).

* Plaintext tokens are returned to the client once and never stored or logged.
* Stored value: ``hmac_sha256(pepper, token)`` as lowercase hex (64 chars).
* ``pepper`` is a server secret (``PONKI_TOKEN_PEPPER``, >= 32 bytes), never in Git or DB.
* Pure standard library so it runs unchanged in CPython and Pyodide.
"""

import base64
import hashlib
import hmac
import secrets
import uuid

from ponki_contracts.auth import (
    ADMIN_TOKEN_PREFIX,
    SESSION_TOKEN_PREFIX,
    WORKER_TOKEN_PREFIX,
    Role,
    token_role,
)
from ponki_contracts.sessions import LOGIN_CODE_ALPHABET, LOGIN_CODE_LENGTH

MIN_PEPPER_BYTES = 32
_PREFIXES = {
    Role.ADMIN: ADMIN_TOKEN_PREFIX,
    Role.WORKER: WORKER_TOKEN_PREFIX,
    Role.SESSION: SESSION_TOKEN_PREFIX,
}


def generate_token(role: Role) -> str:
    body = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    return _PREFIXES[role] + body


def generate_login_code() -> str:
    return "".join(secrets.choice(LOGIN_CODE_ALPHABET) for _ in range(LOGIN_CODE_LENGTH))


def hash_login_code(code: str, pepper: bytes) -> str:
    """Keyed like tokens, in its own domain so a code hash can never match a token hash."""
    return hash_token(f"login-code:{code}", pepper)


def hash_token(token: str, pepper: bytes) -> str:
    if len(pepper) < MIN_PEPPER_BYTES:
        raise ValueError(f"pepper must be at least {MIN_PEPPER_BYTES} bytes")
    return hmac.new(pepper, token.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_token(token: str, expected_hash: str, pepper: bytes) -> bool:
    """Constant-time comparison. Malformed tokens are rejected before hashing."""
    if token_role(token) is None:
        return False
    return hmac.compare_digest(hash_token(token, pepper), expected_hash)


def lease_token_fingerprint(lease_token: uuid.UUID) -> str:
    """Non-reversible fingerprint stored in job_events to make finish calls idempotent
    without persisting the lease token itself after the job leaves RUNNING."""
    return hashlib.sha256(lease_token.bytes).hexdigest()
