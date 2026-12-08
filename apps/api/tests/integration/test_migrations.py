"""Alembic migrations against real PostgreSQL: reproducibility, constraints, indexes."""

import uuid

import asyncpg
import pytest

pytestmark = pytest.mark.postgres

EXPECTED_TABLES = {
    "users",
    "workers",
    "worker_tokens",
    "jobs",
    "job_events",
    "artifacts",
    "approvals",
    "benchmark_targets",
    "benchmark_user_defaults",
    "benchmark_runs",
    "benchmark_attempts",
    "benchmark_questions",
    "benchmark_results",
    "benchmark_events",
    "alembic_version",
}
EXPECTED_INDEXES = {
    "jobs_claim_idx",
    "jobs_lease_expiry_idx",
    "jobs_deadline_idx",
    "jobs_user_created_idx",
    "jobs_user_status_created_idx",
    "jobs_assigned_worker_idx",
    "job_events_job_created_idx",
    "job_events_worker_idx",
    "worker_tokens_worker_idx",
    "workers_user_created_idx",
    "users_email_key",
    "worker_tokens_token_hash_key",
    "jobs_user_idempotency_key",
    "workers_id_user_key",
}


async def _snapshot(conn: asyncpg.Connection, schema: str) -> dict[str, list[str]]:
    """Catalog fingerprint of the schema (tables, columns, constraints, indexes)."""
    columns = await conn.fetch(
        "SELECT table_name, column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = $1 ORDER BY 1, 2",
        schema,
    )
    constraints = await conn.fetch(
        "SELECT conrelid::regclass::text AS t, conname, pg_get_constraintdef(oid) AS def "
        "FROM pg_constraint WHERE connamespace = $1::regnamespace ORDER BY 1, 2",
        schema,
    )
    indexes = await conn.fetch(
        "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = $1 ORDER BY 1", schema
    )
    return {
        "columns": [str(tuple(r)) for r in columns],
        "constraints": [str(tuple(r)) for r in constraints],
        "indexes": [r["indexdef"].replace(f"{schema}.", "") for r in indexes],
    }


async def test_upgrade_from_empty_creates_schema(conn, migrated):
    tables = {
        r["tablename"]
        for r in await conn.fetch("SELECT tablename FROM pg_tables WHERE schemaname = $1", migrated)
    }
    assert tables == EXPECTED_TABLES
    indexes = {
        r["indexname"]
        for r in await conn.fetch(
            "SELECT indexname FROM pg_indexes WHERE schemaname = $1", migrated
        )
    }
    assert indexes >= EXPECTED_INDEXES
    assert await conn.fetchval("SELECT version_num FROM alembic_version") == "0004"


async def test_upgrade_is_reproducible_and_downgrade_is_guarded(conn, migrated, alembic_run):
    before = await _snapshot(conn, migrated)

    # A plain downgrade must refuse: it would drop every table.
    with pytest.raises(RuntimeError, match="allow_destructive"):
        await alembic_run("downgrade", "base")
    assert await conn.fetchval("SELECT count(*) FROM jobs") == 0  # still there

    await alembic_run("downgrade", "base", "allow_destructive=true")
    remaining = await conn.fetchval(
        "SELECT count(*) FROM pg_tables WHERE schemaname = $1 AND tablename <> 'alembic_version'",
        migrated,
    )
    assert remaining == 0

    await alembic_run("upgrade", "head")
    assert await _snapshot(conn, migrated) == before

    # Upgrading an up-to-date schema is a no-op.
    await alembic_run("upgrade", "head")
    assert await _snapshot(conn, migrated) == before


# ------------------------------------------------------------------------- constraints


async def _job(conn, user_id, **overrides):
    values = {
        "user_id": user_id,
        "type": "echo",
        "priority": 50,
        "payload": '{"message": "hi"}',
        "required_capabilities": '["echo"]',
        "max_attempts": 3,
    }
    values.update(overrides)
    cols = ", ".join(values)
    params = ", ".join(f"${i}" for i in range(1, len(values) + 1))
    return await conn.fetchval(
        f"INSERT INTO jobs ({cols}) VALUES ({params}) RETURNING id",  # noqa: S608
        *values.values(),
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"status": "WAITING_APPROVAL"},  # waiting requires a result
        {"type": "shell"},
        {"priority": 101},
        {"priority": -1},
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"attempts": 4},
        {"payload": "[]"},
        {"required_capabilities": '"echo"'},
        {"required_capabilities": '["root"]'},
        {"idempotency_key": "has space"},
        {"status": "RUNNING"},  # running without lease
        {"lease_token": uuid.uuid4()},  # lease outside RUNNING
        {"status": "COMPLETED"},  # terminal requires completed_at and result
    ],
)
async def test_job_check_constraints(conn, user_id, overrides):
    with pytest.raises(asyncpg.CheckViolationError):
        await _job(conn, user_id, **overrides)


async def test_running_requires_complete_lease(conn, user_id, worker):
    wid = worker.identity.worker_id
    # RUNNING with worker + token but no expiry -> rejected.
    with pytest.raises(asyncpg.CheckViolationError):
        await _job(
            conn, user_id, status="RUNNING", assigned_worker_id=wid, lease_token=uuid.uuid4()
        )
    # Complete lease -> accepted.
    job = await _job(
        conn,
        user_id,
        status="RUNNING",
        assigned_worker_id=wid,
        lease_token=uuid.uuid4(),
        attempts=1,
        lease_expires_at=await conn.fetchval("SELECT now() + interval '1 minute'"),
    )
    assert job is not None


async def test_job_cannot_be_assigned_to_worker_of_other_user(conn, worker, make_user):
    stranger = await make_user()
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await _job(conn, stranger, assigned_worker_id=worker.identity.worker_id)


async def test_idempotency_key_unique_per_user(conn, user_id, make_user):
    await _job(conn, user_id, idempotency_key="k1")
    with pytest.raises(asyncpg.UniqueViolationError):
        await _job(conn, user_id, idempotency_key="k1")
    # Same key for another user is fine; NULL keys never conflict.
    await _job(conn, await make_user(), idempotency_key="k1")
    await _job(conn, user_id)
    await _job(conn, user_id)


async def test_job_events_are_append_only(conn, user_id):
    job = await _job(conn, user_id)
    await conn.execute("INSERT INTO job_events (job_id, event_type) VALUES ($1, 'created')", job)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("UPDATE job_events SET metadata = '{\"x\": 1}'")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("DELETE FROM job_events")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await conn.execute("TRUNCATE job_events")
    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute("INSERT INTO job_events (job_id, event_type) VALUES ($1, 'bogus')", job)
    # History cannot be orphaned by deleting the job either.
    with pytest.raises(asyncpg.RestrictViolationError):
        await conn.execute("DELETE FROM jobs WHERE id = $1", job)


async def test_user_email_must_be_normalised(conn):
    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute("INSERT INTO users (name, email) VALUES ('X', ' Admin@Example.test')")
    with pytest.raises(asyncpg.CheckViolationError):
        await conn.execute("INSERT INTO users (name, email, role) VALUES ('X', 'a@b.c', 'root')")
    await conn.execute("INSERT INTO users (name, email) VALUES ('X', 'admin@example.test')")
    with pytest.raises(asyncpg.UniqueViolationError):
        await conn.execute("INSERT INTO users (name, email) VALUES ('Y', 'admin@example.test')")


async def test_worker_token_hash_format_and_capabilities(conn, user_id):
    wid = await conn.fetchval(
        "INSERT INTO workers (user_id, name, capabilities) VALUES ($1, 'w', '[\"echo\"]') "
        "RETURNING id",
        user_id,
    )
    with pytest.raises(asyncpg.CheckViolationError):  # plaintext-looking token
        await conn.execute(
            "INSERT INTO worker_tokens (worker_id, token_hash, expires_at) "
            "VALUES ($1, 'pkw_plaintext', now() + interval '1 day')",
            wid,
        )
    with pytest.raises(asyncpg.CheckViolationError):  # unknown capability
        await conn.execute(
            "INSERT INTO workers (user_id, name, capabilities) VALUES ($1, 'w', '[\"shell\"]')",
            user_id,
        )
    with pytest.raises(asyncpg.CheckViolationError):  # empty capability set
        await conn.execute(
            "INSERT INTO workers (user_id, name, capabilities) VALUES ($1, 'w', '[]')", user_id
        )


async def test_claim_query_uses_partial_index(conn, user_id):
    # Enough rows that the planner prefers the index; disable seqscan to make the check stable.
    for _ in range(50):
        await _job(conn, user_id)
    await conn.execute("ANALYZE jobs")
    await conn.execute("SET enable_seqscan = off")
    plan = "\n".join(
        r[0]
        for r in await conn.fetch(
            "EXPLAIN SELECT id FROM jobs WHERE user_id = $1 AND status = 'QUEUED' "
            "AND scheduled_at <= now() ORDER BY priority DESC, scheduled_at, created_at, id "
            "LIMIT 1 FOR UPDATE SKIP LOCKED",
            user_id,
        )
    )
    assert "jobs_claim_idx" in plan
