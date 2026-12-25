"""Bearer authentication (ADR-0005): resolve a token into an admin or worker principal.

Authentication answers 401 for anything that is not a currently valid credential (missing,
malformed, unknown, expired, revoked, disabled worker) with one generic message. Role checks
(403) happen only after the credential is proven valid, so a 403 never reveals anything
about an invalid token.
"""

from dataclasses import dataclass
from uuid import UUID

from ponki_api.repositories.interfaces import SessionRepository, WorkerTokenRepository
from ponki_api.repositories.records import WorkerIdentity
from ponki_api.security.tokens import hash_token, verify_token
from ponki_api.settings import Settings
from ponki_contracts.auth import AUTH_SCHEME, Role, token_role


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    user_id: UUID
    role: Role = Role.ADMIN
    session_id: UUID | None = None  # set for a dashboard session (ADR-0029)


@dataclass(frozen=True, slots=True)
class WorkerPrincipal:
    identity: WorkerIdentity
    role: Role = Role.WORKER

    @property
    def worker_id(self) -> UUID:
        return self.identity.worker_id

    @property
    def user_id(self) -> UUID:
        return self.identity.user_id


Principal = AdminPrincipal | WorkerPrincipal


def parse_bearer(authorization: str | None) -> str | None:
    """Return the token from ``Authorization: Bearer <token>`` if well-formed, else None."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != AUTH_SCHEME.lower() or token_role(token) is None:
        return None
    return token


async def authenticate(
    token: str,
    *,
    settings: Settings,
    worker_tokens: WorkerTokenRepository | None,
    sessions: SessionRepository | None = None,
) -> Principal | None:
    """Return the principal for a valid token, or None.

    ``worker_tokens`` and ``sessions`` are only consulted for their own kind of token; pass
    None for an admin token to avoid opening a database connection.
    """
    role = token_role(token)
    if role is Role.ADMIN:
        expected = settings.admin_token_hash.get_secret_value()
        if verify_token(token, expected, settings.pepper_bytes):
            return AdminPrincipal(user_id=settings.admin_user_id)
        return None
    if role is Role.WORKER and worker_tokens is not None:
        identity = await worker_tokens.resolve(hash_token(token, settings.pepper_bytes))
        return WorkerPrincipal(identity) if identity is not None else None
    if role is Role.SESSION and sessions is not None:
        session = await sessions.resolve(hash_token(token, settings.pepper_bytes))
        if session is not None and session.user_id == settings.admin_user_id:
            return AdminPrincipal(
                user_id=session.user_id, role=Role.SESSION, session_id=session.session_id
            )
    return None
