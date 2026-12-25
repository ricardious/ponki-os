"""Authentication scheme, roles and token formats.

* Every authenticated request carries ``Authorization: Bearer <token>``.
* The role is derived from the token, never from the request body.
* Tokens are opaque; the server stores only a keyed hash (see ADR-0005).
"""

import re
from enum import StrEnum

AUTH_HEADER = "Authorization"
AUTH_SCHEME = "Bearer"
REQUEST_ID_HEADER = "X-Request-ID"

ADMIN_TOKEN_PREFIX = "pka_"  # noqa: S105 - public prefix, not a secret
WORKER_TOKEN_PREFIX = "pkw_"  # noqa: S105 - public prefix, not a secret
SESSION_TOKEN_PREFIX = "pks_"  # noqa: S105 - public prefix, not a secret
# Prefix + 43 chars of unpadded base64url (32 random bytes).
TOKEN_BODY_LENGTH = 43
_TOKEN_RE = re.compile(r"^(pka_|pkw_|pks_)[A-Za-z0-9_\-]{43}$")

DEFAULT_WORKER_TOKEN_TTL_DAYS = 90
MAX_WORKER_TOKEN_TTL_DAYS = 365


class Role(StrEnum):
    ADMIN = "admin"
    WORKER = "worker"
    SESSION = "session"  # dashboard sign-in of the administrator (ADR-0029)


_ROLES = {
    ADMIN_TOKEN_PREFIX: Role.ADMIN,
    WORKER_TOKEN_PREFIX: Role.WORKER,
    SESSION_TOKEN_PREFIX: Role.SESSION,
}


def token_role(token: str) -> Role | None:
    """Return the role implied by a well-formed token, or ``None`` if malformed.

    The prefix is only a routing hint: the server must still verify the hash.
    """
    if not _TOKEN_RE.fullmatch(token):
        return None
    return _ROLES[token[:4]]
