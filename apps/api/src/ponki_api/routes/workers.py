from uuid import UUID

from fastapi import APIRouter

from ponki_api.dependencies.auth import Admin, AdminRoot, WorkerSelf
from ponki_api.dependencies.core import AppSettings, Repos
from ponki_api.routes._docs import AUTHED, errors
from ponki_api.services import workers as service
from ponki_contracts.routes import WORKER_HEARTBEAT, WORKER_LIST, WORKER_REGISTER
from ponki_contracts.workers import (
    WorkerHeartbeatRequest,
    WorkerHeartbeatResponse,
    WorkerListResponse,
    WorkerRegisterRequest,
    WorkerRegisterResponse,
)

router = APIRouter(tags=["workers"])


@router.post(
    WORKER_REGISTER.path,
    response_model=WorkerRegisterResponse,
    status_code=WORKER_REGISTER.success_status,
    summary="Enroll a worker (admin). Returns its token once.",
    responses=errors(*AUTHED, 413),
)
async def register_worker(
    body: WorkerRegisterRequest, admin: AdminRoot, settings: AppSettings, repos: Repos
) -> WorkerRegisterResponse:
    return await service.register_worker(
        repos, user_id=admin.user_id, request=body, pepper=settings.pepper_bytes
    )


@router.get(
    WORKER_LIST.path,
    response_model=WorkerListResponse,
    summary="List workers (admin)",
    responses=errors(*AUTHED),
)
async def list_workers(admin: Admin, repos: Repos) -> WorkerListResponse:
    return await service.list_workers(repos, user_id=admin.user_id)


@router.post(
    WORKER_HEARTBEAT.path,
    response_model=WorkerHeartbeatResponse,
    summary="Worker liveness heartbeat (the worker itself)",
    responses=errors(*AUTHED, 413),
)
async def worker_heartbeat(
    worker_id: UUID, body: WorkerHeartbeatRequest, worker: WorkerSelf, repos: Repos
) -> WorkerHeartbeatResponse:
    del worker_id  # equality with the token's worker is enforced by WorkerSelf
    return await service.worker_heartbeat(repos, identity=worker.identity, request=body)
