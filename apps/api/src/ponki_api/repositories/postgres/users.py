"""asyncpg implementation of :class:`~ponki_api.repositories.interfaces.UserRepository`.

Users are created out of band (authorised seed/migration); Phase 1 exposes no public sign-up.
"""

from uuid import UUID

import asyncpg

from ponki_api.repositories.postgres._common import db_errors, user_from_row
from ponki_api.repositories.records import UserRecord

_COLUMNS = "id, name, email, role, created_at, updated_at"
# S608: only the constant column list is interpolated; values are bound parameters.
_BY_ID = f"SELECT {_COLUMNS} FROM users WHERE id = $1"  # noqa: S608
_BY_EMAIL = f"SELECT {_COLUMNS} FROM users WHERE email = lower(btrim($1))"  # noqa: S608


class PostgresUserRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def get(self, user_id: UUID) -> UserRecord | None:
        async with db_errors():
            row = await self._conn.fetchrow(_BY_ID, user_id)
        return None if row is None else user_from_row(row)

    async def get_by_email(self, email: str) -> UserRecord | None:
        async with db_errors():
            row = await self._conn.fetchrow(_BY_EMAIL, email)
        return None if row is None else user_from_row(row)
