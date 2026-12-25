"""Least privilege: the application role gets DML only, never DDL, DELETE or event rewrites.

Creates a throw-away NOLOGIN role in the disposable test cluster (skipped if the test user
lacks CREATEROLE) and runs the real repositories under ``SET ROLE``.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import asyncpg
import pytest

from ponki_api.repositories.postgres import PostgresRepositories
from ponki_api.repositories.records import NewJob
from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import DEFAULT_LEASE_POLICY

pytestmark = pytest.mark.postgres


@pytest.fixture
async def app_role(pg_url: str, pg_schema: str, alembic_run) -> AsyncIterator[str]:
    role = f"ponki_app_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(pg_url)
    try:
        can = await admin.fetchval(
            "SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user"
        )
        if not can:
            pytest.skip("test user cannot create roles")
        await admin.execute(f'CREATE ROLE "{role}" NOLOGIN')
        await alembic_run("upgrade", "head", f"app_role={role}")
        yield role
    finally:
        # Dropping the schema removes every grant, so the role can then be dropped.
        await admin.execute(f'DROP SCHEMA IF EXISTS "{pg_schema}" CASCADE')
        await admin.execute(f'DROP ROLE IF EXISTS "{role}"')
        await admin.close()


async def test_app_role_can_run_queue_but_not_ddl_or_deletes(app_role, pg_connect):
    owner = await pg_connect()
    user_id = await owner.fetchval(
        "INSERT INTO users (name, email) VALUES ('A', 'a@example.test') RETURNING id"
    )
    conn = await pg_connect()
    await conn.execute(f'SET ROLE "{app_role}"')
    repos = PostgresRepositories(conn)

    worker, _ = await repos.workers.create_with_token(
        user_id=user_id,
        name="w",
        capabilities=frozenset({Capability.ECHO}),
        token_hash="b" * 64,
        token_ttl=timedelta(days=1),
    )
    ident = await repos.worker_tokens.resolve("b" * 64)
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
    job = await repos.jobs.claim(worker=ident, job_types=None, lease=DEFAULT_LEASE_POLICY)
    await repos.jobs.complete(
        job.id, worker_id=worker.id, lease_token=job.lease_token, result={"message": "x"}
    )
    assert len(await repos.job_events.list_for_job(job.id, user_id=user_id)) == 3

    for stmt in (
        "DELETE FROM jobs",
        "DELETE FROM job_events",
        "UPDATE job_events SET metadata = '{}'",
        "TRUNCATE jobs",
        "UPDATE approvals SET decision = 'approved'",
        "DELETE FROM approvals",
        "UPDATE artifacts SET sha256 = repeat('0', 64)",
        "DELETE FROM artifacts",
        "UPDATE quiz_events SET payload = '{}'",
        "DELETE FROM quiz_events",
        "DELETE FROM quiz_runs",
        "DELETE FROM quiz_user_defaults",
        "DELETE FROM dashboard_sessions",
        "INSERT INTO users (name, email) VALUES ('B', 'b@example.test')",
        "DROP TABLE jobs",
        "CREATE TABLE evil (id int)",
        "ALTER TABLE jobs DROP CONSTRAINT jobs_lease_coherent",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(stmt)


async def test_0003_removes_inherited_default_privileges(
    pg_url, pg_schema, alembic_run, pg_connect
):
    """Reproduces Neon: broad default privileges existed before the tables were created."""
    role = f"ponki_app_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(pg_url)
    try:
        if not await admin.fetchval(
            "SELECT rolsuper OR rolcreaterole FROM pg_roles WHERE rolname = current_user"
        ):
            pytest.skip("test user cannot create roles")
        await admin.execute(f'CREATE ROLE "{role}" NOLOGIN')
        await admin.execute(f'CREATE SCHEMA IF NOT EXISTS "{pg_schema}"')
        await admin.execute(
            f'ALTER DEFAULT PRIVILEGES IN SCHEMA "{pg_schema}" GRANT ALL ON TABLES TO "{role}"'
        )
        await alembic_run("upgrade", "0002", f"app_role={role}")
        conn = await pg_connect()
        assert await conn.fetchval("SELECT has_table_privilege($1, 'jobs', 'DELETE')", role)
        await alembic_run("upgrade", "head", f"app_role={role}")
        await conn.execute("CREATE TABLE later (id int)")
        rows = await conn.fetch(
            "SELECT c.relname, string_agg(a.privilege_type, ',' ORDER BY a.privilege_type) "
            "FROM pg_class c, aclexplode(c.relacl) a "
            "WHERE c.relnamespace = $1::regnamespace AND a.grantee = $2::regrole GROUP BY 1",
            f'"{pg_schema}"',
            role,
        )
        assert dict(map(tuple, rows)) == {
            "users": "SELECT",
            "workers": "INSERT,SELECT,UPDATE",
            "worker_tokens": "INSERT,SELECT,UPDATE",
            "jobs": "INSERT,SELECT,UPDATE",
            "dashboard_sessions": "INSERT,SELECT,UPDATE",
            "job_events": "INSERT,SELECT",
            "artifacts": "INSERT,SELECT",
            "approvals": "INSERT,SELECT",
            "quiz_targets": "INSERT,SELECT,UPDATE",
            "quiz_user_defaults": "INSERT,SELECT,UPDATE",
            "quiz_runs": "INSERT,SELECT,UPDATE",
            "quiz_attempts": "INSERT,SELECT,UPDATE",
            "quiz_questions": "INSERT,SELECT,UPDATE",
            "quiz_results": "INSERT,SELECT,UPDATE",
            "quiz_events": "INSERT,SELECT",
        }
    finally:
        await admin.execute(f'DROP SCHEMA IF EXISTS "{pg_schema}" CASCADE')
        await admin.execute(f'DROP ROLE IF EXISTS "{role}"')
        await admin.close()
