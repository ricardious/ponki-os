"""Shared fixtures.

PostgreSQL tests require ``PONKI_TEST_DATABASE_URL`` pointing to a *disposable* test
database (never production). Each test runs in its own temporary schema that is dropped
afterwards. Without the variable, ``postgres``-marked tests are skipped.
"""

import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable

import asyncpg
import pytest

PG_URL_ENV = "PONKI_TEST_DATABASE_URL"

ConnectFn = Callable[[], Awaitable[asyncpg.Connection]]


@pytest.fixture
def pg_url() -> str:
    url = os.environ.get(PG_URL_ENV)
    if not url:
        pytest.skip(f"{PG_URL_ENV} not set")
    return url


@pytest.fixture
async def pg_schema(pg_url: str) -> AsyncIterator[str]:
    schema = f"test_{uuid.uuid4().hex[:12]}"
    admin = await asyncpg.connect(pg_url)
    try:
        await admin.execute(f'CREATE SCHEMA "{schema}"')
        yield schema
    finally:
        await admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await admin.close()


@pytest.fixture
async def pg_connect(pg_url: str, pg_schema: str) -> AsyncIterator[ConnectFn]:
    """Factory of *independent* connections bound to the test schema."""
    opened: list[asyncpg.Connection] = []

    async def connect() -> asyncpg.Connection:
        conn = await asyncpg.connect(pg_url, server_settings={"search_path": pg_schema})
        opened.append(conn)
        return conn

    yield connect
    for conn in opened:
        await conn.close()
