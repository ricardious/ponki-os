"""Worker enrollment, listing and liveness."""

from datetime import timedelta
from uuid import UUID

from ponki_api.repositories.interfaces import Repositories
from ponki_api.repositories.records import WorkerIdentity
from ponki_api.security.tokens import generate_token, hash_token
from ponki_api.services import mappers
from ponki_api.services.mappers import worker_view
from ponki_contracts.auth import Role
from ponki_contracts.workers import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    WorkerHeartbeatRequest,
    WorkerHeartbeatResponse,
    WorkerListResponse,
    WorkerRegisterRequest,
    WorkerRegisterResponse,
)


async def register_worker(
    repos: Repositories, *, user_id: UUID, request: WorkerRegisterRequest, pepper: bytes
) -> WorkerRegisterResponse:
    """Create worker + first token atomically. The plaintext token is returned once and
    only its keyed hash is persisted."""
    token = generate_token(Role.WORKER)
    record, expires_at = await repos.workers.create_with_token(
        user_id=user_id,
        name=request.name,
        capabilities=frozenset(request.capabilities),
        token_hash=hash_token(token, pepper),
        token_ttl=timedelta(days=request.token_ttl_days),
    )
    return WorkerRegisterResponse(
        worker=worker_view(record), token=token, token_expires_at=expires_at
    )


async def list_workers(repos: Repositories, *, user_id: UUID) -> WorkerListResponse:
    now = mappers.utcnow()
    records = await repos.workers.list(user_id=user_id)
    return WorkerListResponse(items=[worker_view(r, now=now) for r in records])


async def worker_heartbeat(
    repos: Repositories, *, identity: WorkerIdentity, request: WorkerHeartbeatRequest
) -> WorkerHeartbeatResponse:
    """Updates ``last_heartbeat`` only; job leases are renewed per job (ADR-0006).

    ``agent_version``/``running_jobs`` are accepted for forward compatibility but are not
    persisted in Phase 1 (no column in DATABASE.md).
    """
    del request
    server_time = await repos.workers.touch_heartbeat(identity.worker_id)
    return WorkerHeartbeatResponse(
        server_time=server_time, poll_interval_seconds=DEFAULT_POLL_INTERVAL_SECONDS
    )
