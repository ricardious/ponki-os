"""asyncpg implementation of the artifact metadata repository (files stay on the worker)."""

from collections.abc import Sequence
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import NotFoundError
from ponki_api.repositories.postgres._common import as_uuid, db_errors
from ponki_api.repositories.records import ArtifactRecord

_LIST_FOR_JOB = """
SELECT a.id, j.id AS job_id, a.name, a.media_type, a.size_bytes, a.sha256, a.created_at
FROM jobs j LEFT JOIN artifacts a ON a.job_id = j.id
WHERE j.id = $1 AND j.user_id = $2
ORDER BY a.name
"""


class PostgresArtifactRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def list_for_job(self, job_id: UUID, *, user_id: UUID) -> Sequence[ArtifactRecord]:
        async with db_errors():
            rows = await self._conn.fetch(_LIST_FOR_JOB, job_id, user_id)
        if not rows:  # job unknown or owned by another user (do not leak which)
            raise NotFoundError("job not found")
        return [
            ArtifactRecord(
                id=as_uuid(r["id"]),
                job_id=as_uuid(r["job_id"]),
                name=r["name"],
                media_type=r["media_type"],
                size_bytes=r["size_bytes"],
                sha256=r["sha256"],
                created_at=r["created_at"],
            )
            for r in rows
            if r["id"] is not None
        ]
