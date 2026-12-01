"""``GET /api/v1/status``."""

from typing import Literal
from uuid import UUID

from ponki_api.dependencies.core import RepositoryScope
from ponki_api.repositories.errors import DatabaseUnavailableError
from ponki_api.services import mappers
from ponki_api.services.mappers import ONLINE_WINDOW
from ponki_contracts import API_VERSION, CONTRACTS_VERSION
from ponki_contracts.lifecycle import JobStatus
from ponki_contracts.workers import StatusResponse


async def get_status(scope: RepositoryScope, *, user_id: UUID) -> StatusResponse:
    """Reports ``database: unavailable`` instead of failing when PostgreSQL is down."""
    workers_online = 0
    jobs_by_status = {status.value: 0 for status in JobStatus}
    database: Literal["ok", "unavailable"] = "unavailable"
    try:
        repos = await scope.get()
        if await repos.health.ping():
            database = "ok"
            workers_online = await repos.workers.count_online(user_id=user_id, window=ONLINE_WINDOW)
            counts = await repos.jobs.count_by_status(user_id=user_id)
            jobs_by_status |= {status.value: n for status, n in counts.items()}
    except DatabaseUnavailableError:
        database = "unavailable"
    return StatusResponse(
        api_version=API_VERSION,
        contracts_version=CONTRACTS_VERSION,
        database=database,
        server_time=mappers.utcnow(),
        workers_online=workers_online,
        jobs_by_status=jobs_by_status,
    )
