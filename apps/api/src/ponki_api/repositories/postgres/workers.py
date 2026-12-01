"""asyncpg implementations of the worker and worker-token repositories (ADR-0005).

Only ``token_hash`` (HMAC-SHA256 hex produced by ``ponki_api.security.tokens.hash_token``)
ever reaches the database; plaintext tokens are never passed to these classes.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import NotFoundError
from ponki_api.repositories.postgres._common import (
    WORKER_COLUMNS,
    as_uuid,
    db_errors,
    dump_capabilities,
    load_capabilities,
    worker_from_row,
)
from ponki_api.repositories.records import WorkerIdentity, WorkerRecord
from ponki_contracts.jobs import Capability

_CREATE_WITH_TOKEN = f"""
WITH w AS (
    INSERT INTO workers (user_id, name, capabilities)
    VALUES ($1, $2, $3::jsonb)
    RETURNING {WORKER_COLUMNS}
), t AS (
    INSERT INTO worker_tokens (worker_id, token_hash, expires_at)
    SELECT w.id, $4, now() + $5::interval FROM w
    RETURNING expires_at
)
SELECT w.*, t.expires_at AS token_expires_at FROM w, t
"""  # noqa: S608 - only constant column lists are interpolated; values are bound parameters
_GET = f"SELECT {WORKER_COLUMNS} FROM workers WHERE id = $1 AND user_id = $2"  # noqa: S608
_LIST = f"SELECT {WORKER_COLUMNS} FROM workers WHERE user_id = $1 ORDER BY created_at, id"  # noqa: S608


class PostgresWorkerRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create_with_token(
        self,
        *,
        user_id: UUID,
        name: str,
        capabilities: frozenset[Capability],
        token_hash: str,
        token_ttl: timedelta,
    ) -> tuple[WorkerRecord, datetime]:
        if token_ttl <= timedelta(0):
            raise ValueError("token_ttl must be positive")
        # One statement => worker and token are inserted atomically (or not at all).
        async with db_errors():
            row = await self._conn.fetchrow(
                _CREATE_WITH_TOKEN,
                user_id,
                name,
                dump_capabilities(capabilities),
                token_hash,
                token_ttl,
            )
        if row is None:  # pragma: no cover - INSERT ... RETURNING always yields a row
            raise RuntimeError("worker insert returned no row")
        return worker_from_row(row), row["token_expires_at"]

    async def get(self, worker_id: UUID, *, user_id: UUID) -> WorkerRecord | None:
        async with db_errors():
            row = await self._conn.fetchrow(_GET, worker_id, user_id)
        return None if row is None else worker_from_row(row)

    async def list(self, *, user_id: UUID) -> Sequence[WorkerRecord]:
        async with db_errors():
            rows = await self._conn.fetch(_LIST, user_id)
        return [worker_from_row(r) for r in rows]

    async def touch_heartbeat(self, worker_id: UUID) -> datetime:
        async with db_errors():
            ts = await self._conn.fetchval(
                "UPDATE workers SET last_heartbeat = now(), updated_at = now() "
                "WHERE id = $1 RETURNING last_heartbeat",
                worker_id,
            )
        if ts is None:
            raise NotFoundError("worker not found")
        return ts

    async def set_enabled(self, worker_id: UUID, *, user_id: UUID, enabled: bool) -> None:
        async with db_errors():
            found = await self._conn.fetchval(
                "UPDATE workers SET enabled = $3, updated_at = now() "
                "WHERE id = $1 AND user_id = $2 RETURNING id",
                worker_id,
                user_id,
                enabled,
            )
        if found is None:
            raise NotFoundError("worker not found")

    async def count_online(self, *, user_id: UUID, window: timedelta) -> int:
        async with db_errors():
            count = await self._conn.fetchval(
                "SELECT count(*) FROM workers WHERE user_id = $1 AND enabled "
                "AND last_heartbeat > now() - $2::interval",
                user_id,
                window,
            )
        return int(count)


class PostgresWorkerTokenRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def resolve(self, token_hash: str) -> WorkerIdentity | None:
        async with db_errors():
            row = await self._conn.fetchrow(
                """
                SELECT t.id AS token_id, w.id AS worker_id, w.user_id, w.capabilities
                FROM worker_tokens t
                JOIN workers w ON w.id = t.worker_id
                WHERE t.token_hash = $1 AND t.revoked_at IS NULL AND t.expires_at > now()
                  AND w.enabled
                """,
                token_hash,
            )
        if row is None:
            return None
        return WorkerIdentity(
            worker_id=as_uuid(row["worker_id"]),
            user_id=as_uuid(row["user_id"]),
            token_id=as_uuid(row["token_id"]),
            capabilities=load_capabilities(row["capabilities"]),
        )

    async def revoke(self, token_id: UUID) -> None:
        """Idempotent: revoking an already revoked token keeps the original ``revoked_at``."""
        async with db_errors():
            found = await self._conn.fetchval(
                "UPDATE worker_tokens SET revoked_at = coalesce(revoked_at, now()) "
                "WHERE id = $1 RETURNING id",
                token_id,
            )
        if found is None:
            raise NotFoundError("token not found")

    async def revoke_all_for_worker(self, worker_id: UUID) -> int:
        """Revoke every active token of the worker; returns how many were newly revoked."""
        async with db_errors():
            status = await self._conn.execute(
                "UPDATE worker_tokens SET revoked_at = now() "
                "WHERE worker_id = $1 AND revoked_at IS NULL",
                worker_id,
            )
        return int(status.split()[-1])
