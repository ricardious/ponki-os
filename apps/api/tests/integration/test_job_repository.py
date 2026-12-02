"""PostgresJobRepository behaviour against real PostgreSQL (single connection semantics)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from ponki_api.repositories.errors import (
    IdempotencyConflictError,
    InvalidJobTransitionError,
    LeaseLostError,
    NotFoundError,
)
from ponki_api.repositories.postgres import InvalidCursorError
from ponki_api.repositories.records import NewJob
from ponki_api.security.tokens import lease_token_fingerprint
from ponki_contracts.errors import LeaseLostReason
from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import (
    DEFAULT_LEASE_POLICY,
    DEFAULT_RETRY_POLICY,
    JobEventType,
    JobStatus,
    RetryPolicy,
)

pytestmark = pytest.mark.postgres

LEASE = DEFAULT_LEASE_POLICY
RETRY = DEFAULT_RETRY_POLICY
ERROR = {"code": "boom", "message": "handler failed", "retryable": True}


def new_job(user_id: uuid.UUID, **overrides) -> NewJob:
    values = {
        "user_id": user_id,
        "type": JobType.ECHO,
        "payload": {"message": "hello"},
        "required_capabilities": frozenset({Capability.ECHO}),
        "priority": 50,
        "max_attempts": 3,
        "scheduled_at": None,
        "deadline_at": None,
        "idempotency_key": None,
    }
    values.update(overrides)
    return NewJob(**values)


async def event_types(repos, job_id, user_id) -> list[JobEventType]:
    return [e.event_type for e in await repos.job_events.list_for_job(job_id, user_id=user_id)]


async def claim(repos, worker, **kw):
    return await repos.jobs.claim(worker=worker.identity, job_types=None, lease=LEASE, **kw)


# ------------------------------------------------------------------------------ create


async def test_create_persists_queued_job_and_event(repos, user_id):
    out = await repos.jobs.create(new_job(user_id))
    job = out.job
    assert out.created
    assert job.status is JobStatus.QUEUED
    assert job.attempts == 0
    assert job.lease_token is None
    assert job.payload == {"message": "hello"}
    assert job.required_capabilities == frozenset({Capability.ECHO})
    assert job.scheduled_at == job.created_at  # defaulted to DB now()
    assert await event_types(repos, job.id, user_id) == [JobEventType.CREATED]


async def test_idempotent_create_returns_original(repos, user_id):
    first = await repos.jobs.create(new_job(user_id, idempotency_key="abc"))
    again = await repos.jobs.create(new_job(user_id, idempotency_key="abc"))
    assert first.created
    assert not again.created
    assert again.job.id == first.job.id
    assert await repos.jobs.count_by_status(user_id=user_id) == {
        JobStatus.QUEUED: 1,
        JobStatus.RUNNING: 0,
        JobStatus.COMPLETED: 0,
        JobStatus.FAILED: 0,
        JobStatus.CANCELLED: 0,
        JobStatus.WAITING_APPROVAL: 0,
        JobStatus.REJECTED: 0,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"payload": {"message": "different"}},
        {"priority": 60},
        {"max_attempts": 5},
        {"scheduled_at": datetime(2030, 1, 1, tzinfo=UTC)},
        {"deadline_at": datetime(2030, 1, 1, tzinfo=UTC)},
    ],
)
async def test_idempotency_conflict_on_different_request(repos, user_id, change):
    first = await repos.jobs.create(new_job(user_id, idempotency_key="k"))
    with pytest.raises(IdempotencyConflictError) as exc:
        await repos.jobs.create(new_job(user_id, idempotency_key="k", **change))
    assert exc.value.existing_job_id == first.job.id


async def test_idempotent_replay_survives_retry_rescheduling(repos, user_id, worker):
    """A retry moves scheduled_at forward; replaying the original request must still match."""
    first = await repos.jobs.create(new_job(user_id, idempotency_key="k"))
    job = await claim(repos, worker)
    await repos.jobs.fail(
        job.id,
        worker_id=worker.identity.worker_id,
        lease_token=job.lease_token,
        error=ERROR,
        retryable=True,
        retry=RETRY,
    )
    again = await repos.jobs.create(new_job(user_id, idempotency_key="k"))
    assert not again.created
    assert again.job.id == first.job.id


async def test_idempotency_key_is_scoped_per_user(repos, user_id, make_user):
    a = await repos.jobs.create(new_job(user_id, idempotency_key="shared"))
    b = await repos.jobs.create(new_job(await make_user(), idempotency_key="shared"))
    assert a.created
    assert b.created
    assert a.job.id != b.job.id


# ------------------------------------------------------------------------------- reads


async def test_get_and_events_hide_foreign_jobs(repos, user_id, make_user):
    job = (await repos.jobs.create(new_job(user_id))).job
    stranger = await make_user()
    assert await repos.jobs.get(job.id, user_id=stranger) is None
    assert (await repos.jobs.get(job.id, user_id=user_id)).id == job.id
    with pytest.raises(NotFoundError):
        await repos.job_events.list_for_job(job.id, user_id=stranger)
    with pytest.raises(NotFoundError):
        await repos.jobs.cancel(job.id, user_id=stranger, reason=None)


async def test_list_keyset_pagination_and_status_filter(repos, user_id, make_user):
    ids = [(await repos.jobs.create(new_job(user_id))).job.id for _ in range(5)]
    await repos.jobs.create(new_job(await make_user()))  # other user's job never listed
    await repos.jobs.cancel(ids[0], user_id=user_id, reason=None)

    seen, cursor = [], None
    while True:
        page = await repos.jobs.list(user_id=user_id, status=None, limit=2, cursor=cursor)
        seen.extend(j.id for j in page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor
    assert sorted(seen) == sorted(ids)
    assert len(seen) == len(set(seen))
    created = [
        (j.created_at, j.id) for j in [await repos.jobs.get(i, user_id=user_id) for i in seen]
    ]
    assert created == sorted(created, reverse=True)

    queued = await repos.jobs.list(user_id=user_id, status=JobStatus.QUEUED, limit=100, cursor=None)
    assert {j.id for j in queued.items} == set(ids[1:])
    page = await repos.jobs.list(user_id=user_id, status=JobStatus.QUEUED, limit=1, cursor=None)
    page2 = await repos.jobs.list(
        user_id=user_id, status=JobStatus.QUEUED, limit=100, cursor=page.next_cursor
    )
    assert len(page2.items) == 3
    assert all(j.status is JobStatus.QUEUED for j in page2.items)

    with pytest.raises(InvalidCursorError):
        await repos.jobs.list(user_id=user_id, status=None, limit=10, cursor="not-a-cursor")


# ------------------------------------------------------------------------------- claim


async def test_claim_sets_lease_and_event(repos, user_id, worker):
    created = (await repos.jobs.create(new_job(user_id))).job
    job = await claim(repos, worker)
    assert job.id == created.id
    assert job.status is JobStatus.RUNNING
    assert job.attempts == 1
    assert job.assigned_worker_id == worker.identity.worker_id
    assert job.lease_token is not None
    assert job.lease_expires_at > job.updated_at
    events = await repos.job_events.list_for_job(job.id, user_id=user_id)
    assert [e.event_type for e in events] == [JobEventType.CREATED, JobEventType.CLAIMED]
    assert events[1].worker_id == worker.identity.worker_id
    assert events[1].metadata["attempt"] == 1
    assert events[1].metadata["lease_token_sha256"] == lease_token_fingerprint(job.lease_token)
    assert str(job.lease_token) not in str(events[1].metadata)
    assert await claim(repos, worker) is None


async def test_claim_order_priority_then_age(repos, user_id, worker):
    low = (await repos.jobs.create(new_job(user_id, priority=10))).job
    high_old = (await repos.jobs.create(new_job(user_id, priority=90))).job
    high_new = (await repos.jobs.create(new_job(user_id, priority=90))).job
    order = [(await claim(repos, worker)).id for _ in range(3)]
    assert order[0] in {high_old.id, high_new.id}
    assert set(order[:2]) == {high_old.id, high_new.id}
    assert order[2] == low.id


async def test_claim_respects_schedule_deadline_user_and_capabilities(
    repos, conn, user_id, worker, make_user, make_worker
):
    future = await conn.fetchval("SELECT now() + interval '1 hour'")
    past = await conn.fetchval("SELECT now() - interval '1 second'")
    await repos.jobs.create(new_job(user_id, scheduled_at=future))
    expired = (await repos.jobs.create(new_job(user_id))).job
    await conn.execute("UPDATE jobs SET deadline_at = $2 WHERE id = $1", expired.id, past)
    stranger = await make_user()
    await repos.jobs.create(new_job(stranger))
    assert await claim(repos, worker) is None

    # Worker of the other user only sees that user's job.
    foreign = await make_worker(stranger)
    assert (await claim(repos, foreign)).user_id == stranger


async def test_claim_job_types_only_narrow(repos, user_id, worker):
    await repos.jobs.create(new_job(user_id))
    none = await repos.jobs.claim(worker=worker.identity, job_types=frozenset(), lease=LEASE)
    assert none is None
    got = await repos.jobs.claim(
        worker=worker.identity, job_types=frozenset({JobType.ECHO}), lease=LEASE
    )
    assert got is not None


async def test_claim_requires_capabilities(repos, conn, user_id, worker):
    """A worker whose identity lacks the capability never sees the job."""
    await repos.jobs.create(new_job(user_id))
    from dataclasses import replace

    powerless = replace(worker.identity, capabilities=frozenset())
    assert await repos.jobs.claim(worker=powerless, job_types=None, lease=LEASE) is None
    assert await claim(repos, worker) is not None


# --------------------------------------------------------------------- lease lifecycle


async def test_renew_extends_only_valid_lease(repos, conn, user_id, worker, expire_lease):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    wid = worker.identity.worker_id
    renewed = await repos.jobs.renew_lease(
        job.id, worker_id=wid, lease_token=job.lease_token, lease=LEASE
    )
    assert renewed >= job.lease_expires_at

    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.renew_lease(job.id, worker_id=wid, lease_token=uuid.uuid4(), lease=LEASE)
    assert exc.value.reason is LeaseLostReason.NOT_OWNER

    await expire_lease(job.id)
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.renew_lease(
            job.id, worker_id=wid, lease_token=job.lease_token, lease=LEASE
        )
    assert exc.value.reason is LeaseLostReason.EXPIRED
    # Renewal never writes events (too noisy).
    assert await event_types(repos, job.id, user_id) == [JobEventType.CREATED, JobEventType.CLAIMED]


async def test_complete_and_idempotent_replay(repos, user_id, worker):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    wid = worker.identity.worker_id
    out = await repos.jobs.complete(
        job.id, worker_id=wid, lease_token=job.lease_token, result={"message": "hello"}
    )
    assert not out.replayed
    assert out.job.status is JobStatus.COMPLETED
    assert out.job.result == {"message": "hello"}
    assert out.job.lease_token is None
    assert out.job.lease_expires_at is None
    assert out.job.completed_at is not None
    assert out.job.assigned_worker_id == wid  # kept for traceability

    replay = await repos.jobs.complete(
        job.id, worker_id=wid, lease_token=job.lease_token, result={"message": "OTHER"}
    )
    assert replay.replayed
    assert replay.job.result == {"message": "hello"}  # never overwritten
    assert replay.job.updated_at == out.job.updated_at
    assert await event_types(repos, job.id, user_id) == [
        JobEventType.CREATED,
        JobEventType.CLAIMED,
        JobEventType.COMPLETED,
    ]

    # Same lease, other outcome -> finished; renew after completion -> finished.
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.fail(
            job.id,
            worker_id=wid,
            lease_token=job.lease_token,
            error=ERROR,
            retryable=True,
            retry=RETRY,
        )
    assert exc.value.reason is LeaseLostReason.FINISHED
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.renew_lease(
            job.id, worker_id=wid, lease_token=job.lease_token, lease=LEASE
        )
    assert exc.value.reason is LeaseLostReason.FINISHED


async def test_expired_lease_result_is_rejected(repos, user_id, worker, expire_lease):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    await expire_lease(job.id)
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.complete(
            job.id,
            worker_id=worker.identity.worker_id,
            lease_token=job.lease_token,
            result={"message": "late"},
        )
    assert exc.value.reason is LeaseLostReason.EXPIRED
    stored = await repos.jobs.get(job.id, user_id=user_id)
    assert stored.status is JobStatus.RUNNING
    assert stored.result is None


async def test_other_worker_cannot_use_lease(
    repos, user_id, worker, other_worker, make_user, make_worker
):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    # Same user, other worker, even with the right token -> not_owner.
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.complete(
            job.id,
            worker_id=other_worker.identity.worker_id,
            lease_token=job.lease_token,
            result={"message": "x"},
        )
    assert exc.value.reason is LeaseLostReason.NOT_OWNER
    # Worker of another user -> the job does not exist for it.
    foreign = await make_worker(await make_user())
    with pytest.raises(NotFoundError):
        await repos.jobs.complete(
            job.id,
            worker_id=foreign.identity.worker_id,
            lease_token=job.lease_token,
            result={"message": "x"},
        )
    with pytest.raises(NotFoundError):
        await repos.jobs.renew_lease(
            uuid.uuid4(),
            worker_id=worker.identity.worker_id,
            lease_token=uuid.uuid4(),
            lease=LEASE,
        )


async def test_superseded_lease_after_recovery_and_reclaim(
    repos, user_id, worker, other_worker, expire_lease
):
    await repos.jobs.create(new_job(user_id))
    first = await claim(repos, worker)
    await expire_lease(first.id)

    report = await repos.jobs.recover_expired(retry=RetryPolicy(base_delay=timedelta(0)))
    assert report.requeued == 1
    assert report.job_ids == [first.id]

    # Before re-claim: the old lease is simply expired.
    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.complete(
            first.id,
            worker_id=worker.identity.worker_id,
            lease_token=first.lease_token,
            result={"message": "late"},
        )
    assert exc.value.reason is LeaseLostReason.EXPIRED

    second = await claim(repos, other_worker)
    assert second.id == first.id
    assert second.attempts == 2
    assert second.lease_token != first.lease_token

    with pytest.raises(LeaseLostError) as exc:
        await repos.jobs.complete(
            first.id,
            worker_id=worker.identity.worker_id,
            lease_token=first.lease_token,
            result={"message": "late"},
        )
    assert exc.value.reason is LeaseLostReason.SUPERSEDED

    done = await repos.jobs.complete(
        second.id,
        worker_id=other_worker.identity.worker_id,
        lease_token=second.lease_token,
        result={"message": "hello"},
    )
    assert done.job.status is JobStatus.COMPLETED
    assert done.job.attempts == 2


# ------------------------------------------------------------------------------- fail


async def test_fail_retryable_requeues_with_backoff(repos, conn, user_id, worker):
    await repos.jobs.create(new_job(user_id, max_attempts=2))
    job = await claim(repos, worker)
    wid = worker.identity.worker_id
    out = await repos.jobs.fail(
        job.id,
        worker_id=wid,
        lease_token=job.lease_token,
        error=ERROR,
        retryable=True,
        retry=RETRY,
    )
    assert out.job.status is JobStatus.QUEUED
    assert out.job.lease_token is None
    assert out.job.error == ERROR
    assert out.job.completed_at is None
    now = await conn.fetchval("SELECT now()")
    delay = out.next_attempt_at - now
    assert timedelta(seconds=29) < delay <= RETRY.delay_for(1)
    assert out.next_attempt_at == out.job.scheduled_at
    assert await claim(repos, worker) is None  # backoff not elapsed yet

    replay = await repos.jobs.fail(
        job.id,
        worker_id=wid,
        lease_token=job.lease_token,
        error=ERROR,
        retryable=True,
        retry=RETRY,
    )
    assert replay.replayed
    assert replay.next_attempt_at == out.next_attempt_at

    # Make it due, claim the last attempt, fail again -> final.
    await conn.execute("UPDATE jobs SET scheduled_at = now() WHERE id = $1", job.id)
    second = await claim(repos, worker)
    final = await repos.jobs.fail(
        job.id,
        worker_id=wid,
        lease_token=second.lease_token,
        error=ERROR,
        retryable=True,
        retry=RETRY,
    )
    assert final.job.status is JobStatus.FAILED
    assert final.next_attempt_at is None
    assert final.job.completed_at is not None
    assert await event_types(repos, job.id, user_id) == [
        JobEventType.CREATED,
        JobEventType.CLAIMED,
        JobEventType.RETRY_SCHEDULED,
        JobEventType.CLAIMED,
        JobEventType.FAILED,
    ]


async def test_fail_non_retryable_is_final(repos, user_id, worker):
    await repos.jobs.create(new_job(user_id, max_attempts=5))
    job = await claim(repos, worker)
    out = await repos.jobs.fail(
        job.id,
        worker_id=worker.identity.worker_id,
        lease_token=job.lease_token,
        error={**ERROR, "retryable": False},
        retryable=False,
        retry=RETRY,
    )
    assert out.job.status is JobStatus.FAILED
    assert out.job.attempts == 1


async def test_fail_after_deadline_is_deadline_exceeded(repos, conn, user_id, worker):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    await conn.execute("UPDATE jobs SET deadline_at = now() - interval '1 s' WHERE id = $1", job.id)
    out = await repos.jobs.fail(
        job.id,
        worker_id=worker.identity.worker_id,
        lease_token=job.lease_token,
        error=ERROR,
        retryable=True,
        retry=RETRY,
    )
    assert out.job.status is JobStatus.FAILED
    assert (await event_types(repos, job.id, user_id))[-1] is JobEventType.DEADLINE_EXCEEDED


# ----------------------------------------------------------------------------- cancel


async def test_cancel_queued_and_running(repos, user_id, worker):
    queued = (await repos.jobs.create(new_job(user_id))).job
    running_src = (await repos.jobs.create(new_job(user_id, priority=99))).job
    running = await claim(repos, worker)
    assert running.id == running_src.id

    c1 = await repos.jobs.cancel(queued.id, user_id=user_id, reason="no longer needed")
    assert c1.status is JobStatus.CANCELLED
    c2 = await repos.jobs.cancel(running.id, user_id=user_id, reason=None)
    assert c2.status is JobStatus.CANCELLED
    assert c2.lease_token is None
    assert c2.completed_at is not None

    # The old worker is told to stop, and cannot finish the job.
    wid = worker.identity.worker_id
    for call in (
        repos.jobs.renew_lease(
            running.id, worker_id=wid, lease_token=running.lease_token, lease=LEASE
        ),
        repos.jobs.complete(
            running.id, worker_id=wid, lease_token=running.lease_token, result={"message": "x"}
        ),
        repos.jobs.fail(
            running.id,
            worker_id=wid,
            lease_token=running.lease_token,
            error=ERROR,
            retryable=True,
            retry=RETRY,
        ),
    ):
        with pytest.raises(LeaseLostError) as exc:
            await call
        assert exc.value.reason is LeaseLostReason.CANCELLED

    with pytest.raises(InvalidJobTransitionError):
        await repos.jobs.cancel(running.id, user_id=user_id, reason=None)
    events = await repos.job_events.list_for_job(running.id, user_id=user_id)
    assert events[-1].event_type is JobEventType.CANCELLED
    assert events[-1].metadata["previous_status"] == "RUNNING"
    assert await claim(repos, worker) is None


# --------------------------------------------------------------------------- recovery


async def test_recover_expired_requeues_then_fails_when_attempts_exhausted(
    repos, conn, user_id, worker, expire_lease
):
    await repos.jobs.create(new_job(user_id, max_attempts=2))
    no_delay = RetryPolicy(base_delay=timedelta(0))
    for attempt in (1, 2):
        job = await claim(repos, worker)
        assert job.attempts == attempt
        await expire_lease(job.id)
        report = await repos.jobs.recover_expired(retry=no_delay)
        assert report.job_ids == [job.id]
    assert report.failed == 1
    assert report.requeued == 0
    stored = await repos.jobs.get(job.id, user_id=user_id)
    assert stored.status is JobStatus.FAILED
    assert stored.error["code"] == "lease_expired"
    assert (await event_types(repos, job.id, user_id)).count(JobEventType.LEASE_EXPIRED) == 2
    # Nothing left to recover; valid leases are never touched.
    assert (await repos.jobs.recover_expired(retry=no_delay)).job_ids == []


async def test_recover_does_not_touch_valid_leases(repos, user_id, worker):
    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    report = await repos.jobs.recover_expired(retry=RETRY)
    assert report.job_ids == []
    assert (await repos.jobs.get(job.id, user_id=user_id)).status is JobStatus.RUNNING


async def test_recover_deadline_exceeded_for_queued_and_running(repos, conn, user_id, worker):
    a = (await repos.jobs.create(new_job(user_id))).job
    await claim(repos, worker)
    b = (await repos.jobs.create(new_job(user_id))).job
    await conn.execute("UPDATE jobs SET deadline_at = now() - interval '1 s'")
    report = await repos.jobs.recover_expired(retry=RETRY)
    assert report.deadline_exceeded == 2
    assert set(report.job_ids) == {a.id, b.id}
    for job_id in (a.id, b.id):
        stored = await repos.jobs.get(job_id, user_id=user_id)
        assert stored.status is JobStatus.FAILED
        assert stored.error["code"] == "deadline_exceeded"


async def test_recover_respects_limit(repos, user_id, worker, expire_lease):
    for _ in range(3):
        await repos.jobs.create(new_job(user_id))
        job = await claim(repos, worker)
        await expire_lease(job.id)
    assert len((await repos.jobs.recover_expired(retry=RETRY, limit=2)).job_ids) == 2
    assert len((await repos.jobs.recover_expired(retry=RETRY, limit=2)).job_ids) == 1


async def test_failed_statement_rolls_back_whole_transition(repos, user_id, worker):
    """State change and event are one statement: a CHECK violation inside PostgreSQL (result is
    not a JSON object) aborts both, leaving the lease intact."""
    import asyncpg

    await repos.jobs.create(new_job(user_id))
    job = await claim(repos, worker)
    with pytest.raises(asyncpg.CheckViolationError):
        await repos.jobs.complete(
            job.id,
            worker_id=worker.identity.worker_id,
            lease_token=job.lease_token,
            result=["not", "an", "object"],  # type: ignore[arg-type]
        )
    stored = await repos.jobs.get(job.id, user_id=user_id)
    assert stored.status is JobStatus.RUNNING
    assert stored.lease_token == job.lease_token
    assert await event_types(repos, job.id, user_id) == [JobEventType.CREATED, JobEventType.CLAIMED]
