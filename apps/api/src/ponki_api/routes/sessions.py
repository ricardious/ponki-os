from fastapi import APIRouter

from ponki_api.dependencies.auth import Admin, AdminRoot
from ponki_api.dependencies.core import AppSettings, Repos
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import sessions as service
from ponki_contracts.routes import (
    LOGIN_CODE_CREATE,
    SESSION_CREATE,
    SESSION_LOGOUT,
    SESSION_REVOKE_ALL,
)
from ponki_contracts.sessions import (
    LoginCodeResponse,
    SessionCreateRequest,
    SessionCreateResponse,
    SessionRevokeResponse,
)

router = APIRouter(tags=["sessions"])


@router.post(
    LOGIN_CODE_CREATE.path,
    response_model=LoginCodeResponse,
    status_code=LOGIN_CODE_CREATE.success_status,
    summary="Create a one-use dashboard login code (administrator token only)",
    responses=errors(*AUTHED),
)
async def create_login_code(
    admin: AdminRoot, settings: AppSettings, repos: Repos
) -> LoginCodeResponse:
    return await service.create_login_code(
        repos, user_id=admin.user_id, pepper=settings.pepper_bytes
    )


@router.post(
    SESSION_CREATE.path,
    response_model=SessionCreateResponse,
    status_code=SESSION_CREATE.success_status,
    summary="Exchange a login code for a dashboard session",
    responses=errors(401, 413, 422, 503),
)
async def create_session(
    body: SessionCreateRequest, settings: AppSettings, repos: Repos
) -> SessionCreateResponse:
    return await service.create_session(repos, request=body, pepper=settings.pepper_bytes)


@router.post(
    SESSION_LOGOUT.path,
    response_model=SessionRevokeResponse,
    summary="Revoke the session making the request",
    responses=errors(*AUTHED),
)
async def logout(admin: Admin, repos: Repos) -> SessionRevokeResponse:
    return await service.logout(repos, session_id=admin.session_id, user_id=admin.user_id)


@router.post(
    SESSION_REVOKE_ALL.path,
    response_model=SessionRevokeResponse,
    summary="Revoke every dashboard session (administrator token only)",
    responses=errors(*AUTHED),
)
async def revoke_all(admin: AdminRoot, repos: Repos) -> SessionRevokeResponse:
    return await service.revoke_all(repos, user_id=admin.user_id)
