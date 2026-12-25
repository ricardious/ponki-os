"""Dashboard sign-in without copying the administrator token (ADR-0029)."""

from datetime import timedelta
from uuid import UUID

from ponki_api.errors import unauthenticated
from ponki_api.repositories.interfaces import Repositories
from ponki_api.security.tokens import (
    generate_login_code,
    generate_token,
    hash_login_code,
    hash_token,
)
from ponki_contracts.auth import Role
from ponki_contracts.sessions import (
    LOGIN_CODE_TTL_MINUTES,
    SESSION_TTL_DAYS,
    LoginCodeResponse,
    SessionCreateRequest,
    SessionCreateResponse,
    SessionRevokeResponse,
)


async def create_login_code(
    repos: Repositories, *, user_id: UUID, pepper: bytes
) -> LoginCodeResponse:
    code = generate_login_code()
    expires_at = await repos.sessions.create_code(
        user_id=user_id,
        code_hash=hash_login_code(code, pepper),
        ttl=timedelta(minutes=LOGIN_CODE_TTL_MINUTES),
    )
    return LoginCodeResponse(code=code, expires_at=expires_at)


async def create_session(
    repos: Repositories, *, request: SessionCreateRequest, pepper: bytes
) -> SessionCreateResponse:
    token = generate_token(Role.SESSION)
    expires_at = await repos.sessions.redeem(
        hash_login_code(request.code.get_secret_value(), pepper),
        token_hash=hash_token(token, pepper),
        ttl=timedelta(days=SESSION_TTL_DAYS),
    )
    if expires_at is None:  # unknown, used, voided or expired: never say which
        raise unauthenticated()
    return SessionCreateResponse(token=token, expires_at=expires_at)


async def logout(
    repos: Repositories, *, session_id: UUID | None, user_id: UUID
) -> SessionRevokeResponse:
    if session_id is None:  # the administrator token is not a session
        return SessionRevokeResponse(revoked=0)
    return SessionRevokeResponse(revoked=await repos.sessions.revoke(session_id, user_id=user_id))


async def revoke_all(repos: Repositories, *, user_id: UUID) -> SessionRevokeResponse:
    return SessionRevokeResponse(revoked=await repos.sessions.revoke_all(user_id=user_id))
