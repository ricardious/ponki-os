from fastapi import APIRouter

from ponki_api.dependencies.auth import Admin
from ponki_api.dependencies.core import RepoScope
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import system
from ponki_contracts.routes import STATUS
from ponki_contracts.workers import StatusResponse

router = APIRouter(tags=["system"])


@router.get(
    STATUS.path,
    response_model=StatusResponse,
    summary="System status (admin)",
    responses=errors(*AUTHED),
)
async def status(admin: Admin, scope: RepoScope) -> StatusResponse:
    return await system.get_status(scope, user_id=admin.user_id)
