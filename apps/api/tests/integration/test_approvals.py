"""Approval gate and artifacts against real PostgreSQL (ADR-0010)."""

import asyncio
import uuid

import asyncpg
import pytest

from ponki_api.repositories.errors import (
    ApprovalMismatchError,
    InvalidJobTransitionError,
    NotFoundError,
)
from ponki_api.repositories.postgres import PostgresRepositories
from ponki_api.repositories.records import NewJob
from ponki_contracts.jobs import Capability, JobType, result_digest
from ponki_contracts.lifecycle import (
    DEFAULT_LEASE_POLICY,
    DEFAULT_RETRY_POLICY,
    JobEventType,
    JobStatus,
)

pytestmark = pytest.mark.postgres

RESULT = {
    "summary": "señal ✓",
    "duration_ms": 5,
    "usage": None,
    "artifacts": [
        {"name": "b/x.txt", "media_type": "text/plain", "size_bytes": 2, "sha256": "b" * 64},
        {"name": "a.txt", "media_type": "text/plain", "size_bytes": 1, "sha256": "a" * 64},
    ],
}
SHA = result_digest(RESULT)


@pytest.fixture
async def codex(make_worker, user_id):
    return await make_worker(user_id, capabilities=frozenset({Capability.AGENT_CODEX}))


@pytest.fixture
def run_agent(repos, user_id, codex):
    async def run(*, gate=True, finish=True):
        payload = {"prompt": "p", "mode": "read_only", "timeout_seconds": 60}
        await repos.jobs.create(
            NewJob(
                user_id=user_id,
                type=JobType.AGENT_CODEX,
                payload=payload | {"requires_approval": gate},
                required_capabilities=frozenset({Capability.AGENT_CODEX}),
                priority=50,
                max_attempts=3,
                scheduled_at=None,
                deadline_at=None,
                idempotency_key=None,
            )
        )
        job = await repos.jobs.claim(
            worker=codex.identity, job_types=None, lease=DEFAULT_LEASE_POLICY
        )
        if not finish:
            return job, None
        lease = {"worker_id": codex.identity.worker_id, "lease_token": job.lease_token}
        out = await repos.jobs.complete(job.id, **lease, result=RESULT)
        return out.job, lease

    return run


async def test_gate_stores_artifacts_and_replays(repos, user_id, run_agent):
    job, lease = await run_agent()
    assert job.status is JobStatus.WAITING_APPROVAL
    assert (job.completed_at, job.lease_token) == (None, None)
    assert result_digest(job.result) == SHA  # survives the JSONB round trip
    replay = await repos.jobs.complete(job.id, **lease, result=RESULT)
    assert replay.replayed
    names = [a.name for a in await repos.artifacts.list_for_job(job.id, user_id=user_id)]
    assert names == ["a.txt", "b/x.txt"]
    with pytest.raises(NotFoundError):
        await repos.artifacts.list_for_job(job.id, user_id=uuid.uuid4())


async def test_approve_is_bound_to_version_owner_and_audited(repos, conn, user_id, run_agent):
    job, lease = await run_agent()
    args = {"approved": True, "subject_sha256": SHA, "note": "ok"}
    with pytest.raises(ApprovalMismatchError):
        await repos.jobs.decide(job.id, user_id=user_id, **args | {"subject_sha256": "0" * 64})
    with pytest.raises(NotFoundError):
        await repos.jobs.decide(job.id, user_id=uuid.uuid4(), **args)
    assert await conn.fetchval("SELECT count(*) FROM approvals") == 0
    done = await repos.jobs.decide(job.id, user_id=user_id, **args)
    assert done.status is JobStatus.COMPLETED
    assert done.completed_at is not None
    assert (await repos.jobs.decide(job.id, user_id=user_id, **args)).status is done.status
    with pytest.raises(InvalidJobTransitionError):
        await repos.jobs.decide(job.id, user_id=user_id, **args | {"approved": False})
    assert (await repos.jobs.complete(job.id, **lease, result=RESULT)).replayed
    events = [e.event_type for e in await repos.job_events.list_for_job(job.id, user_id=user_id)]
    assert events[-2:] == [JobEventType.APPROVAL_REQUESTED, JobEventType.APPROVED]


async def test_concurrent_opposite_decisions_have_one_winner(connect, user_id, run_agent):
    job, _ = await run_agent()
    bundles = [PostgresRepositories(await connect()) for _ in range(2)]
    results = await asyncio.gather(
        *(
            r.jobs.decide(job.id, user_id=user_id, approved=ok, subject_sha256=SHA, note=None)
            for r, ok in zip(bundles, (True, False), strict=True)
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(r, InvalidJobTransitionError) for r in results) == 1


async def test_without_gate_completes_and_waiting_can_be_cancelled(repos, user_id, run_agent):
    assert (await run_agent(gate=False))[0].status is JobStatus.COMPLETED
    waiting, _ = await run_agent()
    cancelled = await repos.jobs.cancel(waiting.id, user_id=user_id, reason=None)
    assert cancelled.status is JobStatus.CANCELLED


async def test_expired_agent_lease_is_never_requeued(repos, user_id, run_agent, expire_lease):
    job, _ = await run_agent(finish=False)
    await expire_lease(job.id)
    report = await repos.jobs.recover_expired(retry=DEFAULT_RETRY_POLICY)
    assert (report.failed, report.requeued) == (1, 0)
    assert (await repos.jobs.get(job.id, user_id=user_id)).status is JobStatus.FAILED


async def test_tables_are_append_only_and_names_relative(conn, run_agent, user_id, repos):
    job, _ = await run_agent()
    await repos.jobs.decide(job.id, user_id=user_id, approved=True, subject_sha256=SHA, note=None)
    for table in ("artifacts", "approvals"):
        for stmt in (f"UPDATE {table} SET created_at = now()", f"DELETE FROM {table}"):  # noqa: S608
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(stmt)
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(f"TRUNCATE {table}")
    for name in ("/abs", "../up", "a/../b", "a//b", "a/", "a\\b"):
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO artifacts (job_id, name, media_type, size_bytes, sha256) "
                "VALUES ($1, $2, 'text/plain', 1, repeat('a', 64))",
                job.id,
                name,
            )
