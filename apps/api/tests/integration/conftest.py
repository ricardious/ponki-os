"""Fixtures for PostgreSQL integration tests.

Every test gets its own throw-away schema (root ``pg_schema`` fixture) migrated with the real
Alembic revisions, so tests exercise exactly the DDL that production would run.
"""

import argparse
import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config

from ponki_api.repositories.postgres import PostgresRepositories
from ponki_api.repositories.records import WorkerIdentity
from ponki_api.security.tokens import generate_token, hash_token
from ponki_contracts.auth import Role
from ponki_contracts.jobs import Capability

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"
TEST_PEPPER = b"test-only-pepper-not-a-secret-0123456789"

ConnectFn = Callable[[], Awaitable[asyncpg.Connection]]


def alembic_config(url: str, schema: str, *extra_x: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.cmd_opts = argparse.Namespace(x=[f"url={url}", f"schema={schema}", *extra_x])
    return cfg


async def run_alembic(url: str, schema: str, action: str, target: str, *extra_x: str) -> None:
    """Run an Alembic command in a thread (env.py owns its own event loop)."""
    cfg = alembic_config(url, schema, *extra_x)
    fn = getattr(command, action)
    await asyncio.to_thread(fn, cfg, target)


@pytest.fixture
async def migrated(pg_url: str, pg_schema: str) -> str:
    await run_alembic(pg_url, pg_schema, "upgrade", "head")
    return pg_schema


@pytest.fixture
async def connect(pg_connect: ConnectFn, migrated: str) -> ConnectFn:
    """Independent connections to the migrated schema."""
    return pg_connect


@pytest.fixture
async def conn(connect: ConnectFn) -> asyncpg.Connection:
    return await connect()


@pytest.fixture
def repos(conn: asyncpg.Connection) -> PostgresRepositories:
    return PostgresRepositories(conn)


async def create_user(conn: asyncpg.Connection, *, email: str | None = None) -> uuid.UUID:
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.test"
    return await conn.fetchval(
        "INSERT INTO users (name, email) VALUES ('Test', $1) RETURNING id", email
    )


@dataclass(frozen=True)
class EnrolledWorker:
    identity: WorkerIdentity
    token: str
    token_hash: str


async def enroll_worker(
    repos: PostgresRepositories,
    user_id: uuid.UUID,
    *,
    name: str = "w",
    capabilities: frozenset[Capability] = frozenset({Capability.ECHO}),
    ttl: timedelta = timedelta(days=1),
) -> EnrolledWorker:
    token = generate_token(Role.WORKER)
    token_hash = hash_token(token, TEST_PEPPER)
    await repos.workers.create_with_token(
        user_id=user_id,
        name=name,
        capabilities=capabilities,
        token_hash=token_hash,
        token_ttl=ttl,
    )
    identity = await repos.worker_tokens.resolve(token_hash)
    assert identity is not None
    return EnrolledWorker(identity=identity, token=token, token_hash=token_hash)


MakeUser = Callable[..., Awaitable[uuid.UUID]]
MakeWorker = Callable[..., Awaitable[EnrolledWorker]]
ExpireLease = Callable[[uuid.UUID], Awaitable[None]]


@pytest.fixture
def make_user(conn: asyncpg.Connection) -> MakeUser:
    async def make(**kwargs: str) -> uuid.UUID:
        return await create_user(conn, **kwargs)

    return make


@pytest.fixture
def make_worker(repos: PostgresRepositories) -> MakeWorker:
    async def make(user: uuid.UUID, **kwargs: object) -> EnrolledWorker:
        return await enroll_worker(repos, user, **kwargs)  # type: ignore[arg-type]

    return make


@pytest.fixture
async def user_id(make_user: MakeUser) -> uuid.UUID:
    return await make_user()


@pytest.fixture
async def worker(make_worker: MakeWorker, user_id: uuid.UUID) -> EnrolledWorker:
    return await make_worker(user_id, name="worker-a")


@pytest.fixture
async def other_worker(make_worker: MakeWorker, user_id: uuid.UUID) -> EnrolledWorker:
    return await make_worker(user_id, name="worker-b")


@pytest.fixture
def expire_lease(conn: asyncpg.Connection) -> ExpireLease:
    """Move a lease into the past using the DB clock (deterministic, no sleeps)."""

    async def expire(job_id: uuid.UUID) -> None:
        await conn.execute(
            "UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = $1",
            job_id,
        )

    return expire


AlembicRun = Callable[..., Awaitable[None]]


@pytest.fixture
def alembic_run(pg_url: str, pg_schema: str) -> AlembicRun:
    """``await alembic_run("upgrade", "head", "app_role=x")`` against the test schema."""

    async def run(action: str, target: str, *extra_x: str) -> None:
        await run_alembic(pg_url, pg_schema, action, target, *extra_x)

    return run
