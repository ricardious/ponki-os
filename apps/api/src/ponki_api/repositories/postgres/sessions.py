"""asyncpg implementation of the dashboard session repository (ADR-0029)."""

from datetime import datetime, timedelta
from uuid import UUID

import asyncpg

from ponki_api.repositories.postgres._common import as_uuid, db_errors
from ponki_api.repositories.records import SessionIdentity


class PostgresSessionRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def create_code(self, *, user_id: UUID, code_hash: str, ttl: timedelta) -> datetime:
        async with db_errors():
            return await self._conn.fetchval(
                """
                WITH voided AS (
                    UPDATE dashboard_sessions SET revoked_at = now()
                    WHERE user_id = $1 AND redeemed_at IS NULL AND revoked_at IS NULL
                )
                INSERT INTO dashboard_sessions (user_id, code_hash, code_expires_at)
                VALUES ($1, $2, now() + $3::interval)
                RETURNING code_expires_at
                """,
                user_id,
                code_hash,
                ttl,
            )

    async def redeem(self, code_hash: str, *, token_hash: str, ttl: timedelta) -> datetime | None:
        # The row lock makes a concurrent second exchange re-check redeemed_at and find nothing.
        async with db_errors():
            return await self._conn.fetchval(
                """
                UPDATE dashboard_sessions
                SET token_hash = $2, redeemed_at = now(), expires_at = now() + $3::interval
                WHERE code_hash = $1 AND redeemed_at IS NULL AND revoked_at IS NULL
                  AND code_expires_at > now()
                RETURNING expires_at
                """,
                code_hash,
                token_hash,
                ttl,
            )

    async def resolve(self, token_hash: str) -> SessionIdentity | None:
        async with db_errors():
            row = await self._conn.fetchrow(
                "SELECT id, user_id FROM dashboard_sessions "
                "WHERE token_hash = $1 AND revoked_at IS NULL AND expires_at > now()",
                token_hash,
            )
        if row is None:
            return None
        return SessionIdentity(session_id=as_uuid(row["id"]), user_id=as_uuid(row["user_id"]))

    async def revoke(self, session_id: UUID, *, user_id: UUID) -> int:
        async with db_errors():
            status = await self._conn.execute(
                "UPDATE dashboard_sessions SET revoked_at = now() "
                "WHERE id = $1 AND user_id = $2 AND revoked_at IS NULL",
                session_id,
                user_id,
            )
        return int(status.split()[-1])

    async def revoke_all(self, *, user_id: UUID) -> int:
        async with db_errors():
            count = await self._conn.fetchval(
                """
                WITH closed AS (
                    UPDATE dashboard_sessions SET revoked_at = now()
                    WHERE user_id = $1 AND revoked_at IS NULL
                    RETURNING expires_at
                )
                SELECT count(*) FROM closed WHERE expires_at > now()
                """,
                user_id,
            )
        return int(count)
