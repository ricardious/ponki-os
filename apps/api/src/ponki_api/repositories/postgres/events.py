"""asyncpg implementations of the job-event (audit) and health repositories."""

from collections.abc import Sequence
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import NotFoundError
from ponki_api.repositories.postgres._common import db_errors, event_from_row
from ponki_api.repositories.records import JobEventRecord

_LIST_FOR_JOB = """
SELECT e.id, e.job_id, e.worker_id, e.event_type, e.metadata, e.created_at
FROM jobs j
LEFT JOIN job_events e ON e.job_id = j.id
WHERE j.id = $1 AND j.user_id = $2
ORDER BY e.created_at, e.id
"""


class PostgresJobEventRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def list_for_job(self, job_id: UUID, *, user_id: UUID) -> Sequence[JobEventRecord]:
        async with db_errors():
            rows = await self._conn.fetch(_LIST_FOR_JOB, job_id, user_id)
        if not rows:  # job unknown or owned by another user (do not leak which)
            raise NotFoundError("job not found")
        return [event_from_row(r) for r in rows if r["id"] is not None]


class PostgresHealthRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def ping(self) -> bool:
        try:
            return await self._conn.fetchval("SELECT 1") == 1
        except Exception:
            return False
