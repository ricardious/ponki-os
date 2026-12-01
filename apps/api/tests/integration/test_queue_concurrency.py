"""Concurrency guarantees with several real, independent PostgreSQL connections.

These are the properties the queue promises (at-least-once, never two *valid* leases):
* concurrent claims never hand out the same job;
* a claim does not block on rows locked by another transaction (SKIP LOCKED);
* concurrent identical idempotent creates produce exactly one job;
* a finish racing with recovery/cancel has exactly one winner;
* concurrent recovery sweeps never process the same job twice.
"""

import asyncio
from collections import Counter
from datetime import timedelta

import pytest

from ponki_api.repositories.errors import LeaseLostError
from ponki_api.repositories.postgres import PostgresRepositories
from ponki_api.repositories.records import NewJob
from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import DEFAULT_LEASE_POLICY, JobStatus, RetryPolicy

pytestmark = pytest.mark.postgres

LEASE = DEFAULT_LEASE_POLICY
NO_DELAY = RetryPolicy(base_delay=timedelta(0))


def new_job(user_id, **kw) -> NewJob:
    base = {
        "user_id": user_id,
        "type": JobType.ECHO,
        "payload": {"message": "hi"},
        "required_capabilities": frozenset({Capability.ECHO}),
        "priority": 50,
        "max_attempts": 3,
        "scheduled_at": None,
        "deadline_at": None,
        "idempotency_key": None,
    }
    base.update(kw)
    return NewJob(**base)


async def bundles(connect, n: int) -> list[PostgresRepositories]:
    return [PostgresRepositories(await connect()) for _ in range(n)]


async def test_claim_skips_row_locked_by_open_transaction(
    connect, repos, user_id, worker, other_worker
):
    await repos.jobs.create(new_job(user_id))
    conn_a, conn_b = await connect(), await connect()
    a, b = PostgresRepositories(conn_a), PostgresRepositories(conn_b)

    tx = conn_a.transaction()
    await tx.start()
    try:
        got_a = await a.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE)
        assert got_a is not None
        # A has not committed: B must neither block nor see the job.
        got_b = await asyncio.wait_for(
            b.jobs.claim(worker=other_worker.identity, job_types=None, lease=LEASE), timeout=5
        )
        assert got_b is None
    finally:
        await tx.commit()
    stored = await repos.jobs.get(got_a.id, user_id=user_id)
    assert stored.assigned_worker_id == worker.identity.worker_id


async def test_two_workers_never_hold_the_same_valid_lease(
    connect, repos, user_id, worker, other_worker
):
    """Many rounds of a single job raced by two workers on two connections."""
    a, b = await bundles(connect, 2)
    for _ in range(25):
        await repos.jobs.create(new_job(user_id))
        got = await asyncio.gather(
            a.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE),
            b.jobs.claim(worker=other_worker.identity, job_types=None, lease=LEASE),
        )
        winners = [j for j in got if j is not None]
        # SKIP LOCKED may make the loser see nothing; it can never see the same job.
        assert len(winners) <= 1
        if not winners:  # both raced past each other (rare); one later poll gets it
            winners = [await a.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE)]
        assert winners[0] is not None
        running = await repos.jobs.count_by_status(user_id=user_id)
        assert running[JobStatus.QUEUED] == 0


async def test_concurrent_drain_distributes_distinct_jobs(
    connect, repos, conn, user_id, make_worker
):
    n_jobs, n_workers = 60, 6
    for i in range(n_jobs):
        await repos.jobs.create(new_job(user_id, priority=i % 101))
    workers = [await make_worker(user_id, name=f"w{i}") for i in range(n_workers)]
    conns = await bundles(connect, n_workers)

    async def drain(r: PostgresRepositories, w) -> list:
        claimed = []
        idle = 0
        while idle < 3:
            job = await r.jobs.claim(worker=w.identity, job_types=None, lease=LEASE)
            if job is None:
                idle += 1
                continue
            idle = 0
            claimed.append(job.id)
            await r.jobs.complete(
                job.id,
                worker_id=w.identity.worker_id,
                lease_token=job.lease_token,
                result={"message": "hi"},
            )
        return claimed

    results = await asyncio.gather(*(drain(r, w) for r, w in zip(conns, workers, strict=True)))
    flat = [j for r in results for j in r]
    assert len(flat) == n_jobs
    assert len(set(flat)) == n_jobs
    counts = await repos.jobs.count_by_status(user_id=user_id)
    assert counts[JobStatus.COMPLETED] == n_jobs
    # Exactly one claimed + one completed event per job.
    per_type = Counter(
        r["event_type"] for r in await conn.fetch("SELECT event_type FROM job_events")
    )
    assert per_type["claimed"] == n_jobs
    assert per_type["completed"] == n_jobs


async def test_concurrent_identical_idempotent_creates_make_one_job(connect, repos, user_id):
    clients = await bundles(connect, 8)
    outcomes = await asyncio.gather(
        *(c.jobs.create(new_job(user_id, idempotency_key="same-request")) for c in clients)
    )
    assert len({o.job.id for o in outcomes}) == 1
    assert sum(o.created for o in outcomes) == 1
    counts = await repos.jobs.count_by_status(user_id=user_id)
    assert counts[JobStatus.QUEUED] == 1


async def test_complete_racing_recovery_has_single_winner(
    connect, repos, conn, user_id, worker, expire_lease
):
    """Lease just expired: worker's late completion and the recovery sweep race."""
    a, b = await bundles(connect, 2)
    for _ in range(10):
        await repos.jobs.create(new_job(user_id, max_attempts=10))
        job = await repos.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE)
        await expire_lease(job.id)
        complete, report = await asyncio.gather(
            a.jobs.complete(
                job.id,
                worker_id=worker.identity.worker_id,
                lease_token=job.lease_token,
                result={"message": "late"},
            ),
            b.jobs.recover_expired(retry=NO_DELAY),
            return_exceptions=True,
        )
        # An expired lease can never complete, whatever the interleaving.
        assert isinstance(complete, LeaseLostError)
        assert not isinstance(report, BaseException)
        stored = await repos.jobs.get(job.id, user_id=user_id)
        assert stored.status in {JobStatus.QUEUED, JobStatus.RUNNING}
        assert stored.result is None
        await repos.jobs.cancel(job.id, user_id=user_id, reason="cleanup")


async def test_complete_racing_cancel_has_single_winner(connect, repos, user_id, worker):
    a, b = await bundles(connect, 2)
    outcomes = Counter()
    for _ in range(20):
        await repos.jobs.create(new_job(user_id))
        job = await repos.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE)
        done, cancelled = await asyncio.gather(
            a.jobs.complete(
                job.id,
                worker_id=worker.identity.worker_id,
                lease_token=job.lease_token,
                result={"message": "hi"},
            ),
            b.jobs.cancel(job.id, user_id=user_id, reason="race"),
            return_exceptions=True,
        )
        stored = await repos.jobs.get(job.id, user_id=user_id)
        if stored.status is JobStatus.COMPLETED:
            assert not isinstance(done, BaseException)
            assert isinstance(cancelled, BaseException)  # InvalidJobTransitionError
            outcomes["completed"] += 1
        else:
            assert stored.status is JobStatus.CANCELLED
            assert isinstance(done, LeaseLostError)
            assert not isinstance(cancelled, BaseException)
            outcomes["cancelled"] += 1
    assert sum(outcomes.values()) == 20


async def test_concurrent_recovery_sweeps_do_not_double_process(
    connect, repos, conn, user_id, make_worker
):
    n = 30
    w = await make_worker(user_id)
    for _ in range(n):
        await repos.jobs.create(new_job(user_id))
        await repos.jobs.claim(worker=w.identity, job_types=None, lease=LEASE)
    await conn.execute("UPDATE jobs SET lease_expires_at = now() - interval '1 s'")
    sweepers = await bundles(connect, 4)
    reports = await asyncio.gather(
        *(s.jobs.recover_expired(retry=NO_DELAY, limit=10) for s in sweepers)
    )
    while True:  # finish whatever the bounded sweeps left
        extra = await repos.jobs.recover_expired(retry=NO_DELAY, limit=10)
        if not extra.job_ids:
            break
        reports.append(extra)
    ids = [j for r in reports for j in r.job_ids]
    assert len(ids) == n
    assert len(set(ids)) == n
    lease_expired = await conn.fetchval(
        "SELECT count(*) FROM job_events WHERE event_type = 'lease_expired'"
    )
    assert lease_expired == n
