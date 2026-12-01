"""Alembic environment for PonkiOS.

* Online mode only, async, via SQLAlchemy's asyncpg dialect. The connection itself is created
  by ``asyncpg.connect(dsn)`` (``async_creator``) so libpq-style DSNs such as Neon's
  ``?sslmode=require`` are parsed by asyncpg exactly as the application does.
* The URL comes from ``PONKI_MIGRATIONS_DATABASE_URL`` (or ``-x url=`` for tests). It is never
  written to logs or to this repository.
* Migrations are plain, reviewed SQL (``op.execute``); there is no ORM metadata and therefore
  no autogenerate.
"""

import asyncio
import os
import re
from typing import Any

import asyncpg
from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

URL_ENV = "PONKI_MIGRATIONS_DATABASE_URL"
IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

config = context.config
x_args: dict[str, str] = context.get_x_argument(as_dictionary=True)


def _identifier(name: str, what: str) -> str:
    if not IDENTIFIER.match(name):
        raise ValueError(f"invalid {what} identifier")
    return name


def _dsn() -> str:
    dsn = x_args.get("url") or os.environ.get(URL_ENV)
    if not dsn:
        raise RuntimeError(f"{URL_ENV} is not set")
    return dsn


def _schema() -> str | None:
    schema = x_args.get("schema")
    return _identifier(schema, "schema") if schema else None


def _do_run(connection: Connection) -> None:
    schema = _schema()
    context.configure(
        connection=connection,
        target_metadata=None,
        version_table_schema=schema,
        transaction_per_migration=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    dsn = _dsn()
    schema = _schema()
    server_settings = {"search_path": schema} if schema else None

    async def creator() -> Any:
        return await asyncpg.connect(dsn, server_settings=server_settings)

    engine = create_async_engine(
        "postgresql+asyncpg://", async_creator=creator, poolclass=pool.NullPool
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_do_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline (--sql) mode is not supported; review the revision SQL instead")

asyncio.run(_run_online())
