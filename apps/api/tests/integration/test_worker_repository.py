"""Worker, token, user, health repositories and the request-scoped factory (real PostgreSQL)."""

import uuid
from contextlib import asynccontextmanager
from datetime import timedelta

import asyncpg
import pytest

from ponki_api.repositories.errors import DatabaseUnavailableError, NotFoundError
from ponki_api.repositories.postgres import PostgresRepositoryFactory
from ponki_api.security.tokens import generate_token, hash_token
from ponki_contracts.auth import Role
from ponki_contracts.jobs import Capability

pytestmark = pytest.mark.postgres

PEPPER = b"test-only-pepper-not-a-secret-0123456789"


async def test_create_with_token_stores_only_hash(repos, conn, user_id):
    token = generate_token(Role.WORKER)
    token_hash = hash_token(token, PEPPER)
    worker, expires_at = await repos.workers.create_with_token(
        user_id=user_id,
        name="laptop",
        capabilities=frozenset({Capability.ECHO}),
        token_hash=token_hash,
        token_ttl=timedelta(days=90),
    )
    assert worker.user_id == user_id
    assert worker.enabled
    assert worker.last_heartbeat is None
    assert worker.capabilities == frozenset({Capability.ECHO})
    assert timedelta(days=89) < expires_at - worker.created_at <= timedelta(days=90)
    dump = await conn.fetchval("SELECT string_agg(t::text, '|') FROM worker_tokens t")
    assert token not in dump
    assert token_hash in dump


async def test_create_with_token_is_atomic(repos, conn, user_id, worker):
    """A duplicate token hash aborts the whole statement: no orphan worker row."""
    before = await conn.fetchval("SELECT count(*) FROM workers")
    with pytest.raises(asyncpg.UniqueViolationError):
        await repos.workers.create_with_token(
            user_id=user_id,
            name="dup",
            capabilities=frozenset({Capability.ECHO}),
            token_hash=worker.token_hash,
            token_ttl=timedelta(days=1),
        )
    assert await conn.fetchval("SELECT count(*) FROM workers") == before


async def test_resolve_rejects_revoked_expired_and_disabled(repos, conn, user_id, make_worker):
    w = await make_worker(user_id)
    ident = await repos.worker_tokens.resolve(w.token_hash)
    assert ident.worker_id == w.identity.worker_id
    assert ident.user_id == user_id
    assert ident.capabilities == frozenset({Capability.ECHO})
    assert await repos.worker_tokens.resolve("0" * 64) is None

    await repos.workers.set_enabled(ident.worker_id, user_id=user_id, enabled=False)
    assert await repos.worker_tokens.resolve(w.token_hash) is None
    await repos.workers.set_enabled(ident.worker_id, user_id=user_id, enabled=True)
    assert await repos.worker_tokens.resolve(w.token_hash) is not None

    await repos.worker_tokens.revoke(ident.token_id)
    await repos.worker_tokens.revoke(ident.token_id)  # idempotent
    assert await repos.worker_tokens.resolve(w.token_hash) is None
    with pytest.raises(NotFoundError):
        await repos.worker_tokens.revoke(uuid.uuid4())

    w2 = await make_worker(user_id)
    await conn.execute(
        "UPDATE worker_tokens SET expires_at = now() - interval '1 s', "
        "created_at = now() - interval '1 day' WHERE token_hash = $1",
        w2.token_hash,
    )
    assert await repos.worker_tokens.resolve(w2.token_hash) is None


async def test_revoke_all_for_worker(repos, conn, worker):
    wid = worker.identity.worker_id
    await conn.execute(
        "INSERT INTO worker_tokens (worker_id, token_hash, expires_at) "
        "VALUES ($1, $2, now() + interval '1 day')",
        wid,
        "a" * 64,
    )
    assert await repos.worker_tokens.revoke_all_for_worker(wid) == 2
    assert await repos.worker_tokens.revoke_all_for_worker(wid) == 0


async def test_worker_reads_are_scoped_and_heartbeat_counts_online(
    repos, conn, user_id, worker, make_user
):
    wid = worker.identity.worker_id
    stranger = await make_user()
    assert await repos.workers.get(wid, user_id=stranger) is None
    assert (await repos.workers.get(wid, user_id=user_id)).id == wid
    assert [w.id for w in await repos.workers.list(user_id=user_id)] == [wid]
    assert await repos.workers.list(user_id=stranger) == []
    with pytest.raises(NotFoundError):
        await repos.workers.set_enabled(wid, user_id=stranger, enabled=False)

    window = timedelta(seconds=120)
    assert await repos.workers.count_online(user_id=user_id, window=window) == 0
    ts = await repos.workers.touch_heartbeat(wid)
    assert (await repos.workers.get(wid, user_id=user_id)).last_heartbeat == ts
    assert await repos.workers.count_online(user_id=user_id, window=window) == 1
    await conn.execute("UPDATE workers SET last_heartbeat = now() - interval '5 minutes'")
    assert await repos.workers.count_online(user_id=user_id, window=window) == 0
    with pytest.raises(NotFoundError):
        await repos.workers.touch_heartbeat(uuid.uuid4())


async def test_worker_heartbeat_does_not_renew_job_leases(repos, conn, user_id, worker):
    from ponki_api.repositories.records import NewJob
    from ponki_contracts.jobs import JobType
    from ponki_contracts.lifecycle import DEFAULT_LEASE_POLICY

    await repos.jobs.create(
        NewJob(
            user_id=user_id,
            type=JobType.ECHO,
            payload={"message": "x"},
            required_capabilities=frozenset({Capability.ECHO}),
            priority=50,
            max_attempts=3,
            scheduled_at=None,
            deadline_at=None,
            idempotency_key=None,
        )
    )
    job = await repos.jobs.claim(worker=worker.identity, job_types=None, lease=DEFAULT_LEASE_POLICY)
    await repos.workers.touch_heartbeat(worker.identity.worker_id)
    stored = await conn.fetchval("SELECT lease_expires_at FROM jobs WHERE id = $1", job.id)
    assert stored == job.lease_expires_at


async def test_users_lookup_normalises_email(repos, make_user):
    uid = await make_user(email="owner@example.test")
    assert (await repos.users.get(uid)).email == "owner@example.test"
    assert (await repos.users.get_by_email("  Owner@Example.TEST ")).id == uid
    assert await repos.users.get_by_email("nobody@example.test") is None


async def test_health_ping(repos, conn):
    assert await repos.health.ping() is True
    await conn.close()
    assert await repos.health.ping() is False


async def test_factory_with_connection_provider(pg_url, migrated):
    class Provider:
        def __init__(self) -> None:
            self.closed = 0

        @asynccontextmanager
        async def acquire(self):
            c = await asyncpg.connect(pg_url, server_settings={"search_path": migrated})
            try:
                yield c
            finally:
                await c.close()
                self.closed += 1

    provider = Provider()
    factory = PostgresRepositoryFactory(provider)
    async with factory() as repos:
        assert await repos.health.ping()
        assert await repos.workers.list(user_id=uuid.uuid4()) == []
    assert provider.closed == 1

    class DownProvider:
        @asynccontextmanager
        async def acquire(self):
            yield await asyncpg.connect("postgresql://nobody@127.0.0.1:1/none", timeout=2)

    with pytest.raises(DatabaseUnavailableError):
        async with PostgresRepositoryFactory(DownProvider())():
            pass
