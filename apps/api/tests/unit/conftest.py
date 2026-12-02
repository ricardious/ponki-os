"""In-memory fakes of the repository Protocols plus API fixtures.

The fakes mirror the *semantics* documented in ``repositories/interfaces.py`` closely
enough to exercise services and routes without PostgreSQL. They are not a substitute for
the real-database tests of the PostgreSQL workstream (atomicity, SKIP LOCKED, constraints).
"""

import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from ponki_api.main import create_app
from ponki_api.repositories.errors import (
    ApprovalMismatchError,
    DatabaseUnavailableError,
    IdempotencyConflictError,
    InvalidJobTransitionError,
    LeaseLostError,
    NotFoundError,
)
from ponki_api.repositories.records import (
    ArtifactRecord,
    CreateJobOutcome,
    FinishOutcome,
    JobPage,
    JobRecord,
    NewJob,
    RecoveryReport,
    WorkerIdentity,
    WorkerRecord,
)
from ponki_api.security.tokens import generate_token, hash_token, lease_token_fingerprint
from ponki_api.services import mappers
from ponki_api.settings import Settings
from ponki_contracts.auth import Role
from ponki_contracts.errors import LeaseLostReason
from ponki_contracts.jobs import Capability, JobType, requires_approval, result_digest
from ponki_contracts.lifecycle import (
    TERMINAL_STATUSES,
    JobStatus,
    JobTrigger,
    LeasePolicy,
    RetryPolicy,
    resolve_failure,
)

PEPPER = "x" * 40
ADMIN_USER_ID = UUID("11111111-1111-4111-8111-111111111111")
OTHER_USER_ID = UUID("22222222-2222-4222-8222-222222222222")
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@dataclass
class _Token:
    id: UUID
    worker_id: UUID
    expires_at: datetime
    revoked: bool = False


@dataclass
class _Finish:
    fingerprint: str
    kind: str  # "complete" | "fail"
    next_attempt_at: datetime | None


@dataclass
class FakeStore:
    now: datetime = T0
    db_up: bool = True
    workers: dict[UUID, WorkerRecord] = field(default_factory=dict)
    tokens: dict[str, _Token] = field(default_factory=dict)
    jobs: dict[UUID, JobRecord] = field(default_factory=dict)
    events: list[tuple[UUID, str, dict[str, Any]]] = field(default_factory=list)
    finishes: dict[UUID, _Finish] = field(default_factory=dict)
    decisions: dict[UUID, tuple[bool, str]] = field(default_factory=dict)
    recover_calls: int = 0

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeWorkers:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def create_with_token(self, *, user_id, name, capabilities, token_hash, token_ttl):
        rec = WorkerRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            name=name,
            capabilities=frozenset(capabilities),
            enabled=True,
            last_heartbeat=None,
            created_at=self.s.now,
            updated_at=self.s.now,
        )
        self.s.workers[rec.id] = rec
        expires = self.s.now + token_ttl
        self.s.tokens[token_hash] = _Token(uuid.uuid4(), rec.id, expires)
        return rec, expires

    async def get(self, worker_id, *, user_id):
        rec = self.s.workers.get(worker_id)
        return rec if rec and rec.user_id == user_id else None

    async def list(self, *, user_id):
        return [w for w in self.s.workers.values() if w.user_id == user_id]

    async def touch_heartbeat(self, worker_id):
        rec = self.s.workers[worker_id]
        self.s.workers[worker_id] = replace(rec, last_heartbeat=self.s.now)
        return self.s.now

    async def set_enabled(self, worker_id, *, user_id, enabled):
        rec = self.s.workers[worker_id]
        self.s.workers[worker_id] = replace(rec, enabled=enabled)

    async def count_online(self, *, user_id, window):
        return sum(
            1
            for w in self.s.workers.values()
            if w.user_id == user_id and w.last_heartbeat and self.s.now - w.last_heartbeat < window
        )


class FakeWorkerTokens:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def resolve(self, token_hash):
        tok = self.s.tokens.get(token_hash)
        if tok is None or tok.revoked or tok.expires_at <= self.s.now:
            return None
        worker = self.s.workers[tok.worker_id]
        if not worker.enabled:
            return None
        return WorkerIdentity(worker.id, worker.user_id, tok.id, worker.capabilities)

    async def revoke(self, token_id):
        for tok in self.s.tokens.values():
            if tok.id == token_id:
                tok.revoked = True

    async def revoke_all_for_worker(self, worker_id):
        n = 0
        for tok in self.s.tokens.values():
            if tok.worker_id == worker_id and not tok.revoked:
                tok.revoked = True
                n += 1
        return n


_IDEMPOTENT_FIELDS = ("type", "payload", "priority", "max_attempts", "scheduled_at", "deadline_at")


class FakeJobs:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    def _event(self, job_id: UUID, kind: str, **meta: Any) -> None:
        self.s.events.append((job_id, kind, meta))

    async def create(self, job: NewJob) -> CreateJobOutcome:
        if job.idempotency_key is not None:
            for rec in self.s.jobs.values():
                if rec.user_id == job.user_id and rec.idempotency_key == job.idempotency_key:
                    same = all(
                        getattr(rec, f) == getattr(job, f)
                        for f in _IDEMPOTENT_FIELDS
                        if not (f == "scheduled_at" and job.scheduled_at is None)
                    )
                    if not same:
                        raise IdempotencyConflictError(rec.id)
                    return CreateJobOutcome(rec, created=False)
        rec = JobRecord(
            id=uuid.uuid4(),
            user_id=job.user_id,
            type=job.type,
            status=JobStatus.QUEUED,
            priority=job.priority,
            payload=job.payload,
            result=None,
            error=None,
            required_capabilities=job.required_capabilities,
            assigned_worker_id=None,
            attempts=0,
            max_attempts=job.max_attempts,
            idempotency_key=job.idempotency_key,
            lease_token=None,
            lease_expires_at=None,
            scheduled_at=job.scheduled_at or self.s.now,
            deadline_at=job.deadline_at,
            created_at=self.s.now,
            updated_at=self.s.now,
            completed_at=None,
        )
        self.s.jobs[rec.id] = rec
        self._event(rec.id, "created")
        return CreateJobOutcome(rec, created=True)

    async def get(self, job_id, *, user_id):
        rec = self.s.jobs.get(job_id)
        return rec if rec and rec.user_id == user_id else None

    async def list(self, *, user_id, status, limit, cursor):
        items = sorted(
            (j for j in self.s.jobs.values() if j.user_id == user_id),
            key=lambda j: (j.created_at, j.id),
            reverse=True,
        )
        if status is not None:
            items = [j for j in items if j.status is status]
        start = int(cursor) if cursor else 0
        page = items[start : start + limit]
        nxt = str(start + limit) if start + limit < len(items) else None
        return JobPage(items=page, next_cursor=nxt)

    async def count_by_status(self, *, user_id):
        out: dict[JobStatus, int] = {}
        for j in self.s.jobs.values():
            if j.user_id == user_id:
                out[j.status] = out.get(j.status, 0) + 1
        return out

    async def claim(self, *, worker: WorkerIdentity, job_types, lease: LeasePolicy):
        now = self.s.now
        candidates = [
            j
            for j in self.s.jobs.values()
            if j.user_id == worker.user_id
            and j.status is JobStatus.QUEUED
            and j.scheduled_at <= now
            and (j.deadline_at is None or j.deadline_at > now)
            and j.attempts < j.max_attempts
            and j.required_capabilities <= worker.capabilities
            and (job_types is None or j.type in job_types)
        ]
        if not candidates:
            return None
        j = min(candidates, key=lambda j: (-j.priority, j.scheduled_at, j.created_at, str(j.id)))
        rec = replace(
            j,
            status=JobStatus.RUNNING,
            attempts=j.attempts + 1,
            assigned_worker_id=worker.worker_id,
            lease_token=uuid.uuid4(),
            lease_expires_at=now + lease.duration,
            updated_at=now,
        )
        self.s.jobs[j.id] = rec
        self._event(j.id, "claimed", attempt=rec.attempts)
        return rec

    def _check_lease(self, job_id: UUID, worker_id: UUID, token: UUID) -> JobRecord:
        rec = self.s.jobs.get(job_id)
        if rec is None:
            raise LeaseLostError(job_id, LeaseLostReason.NOT_OWNER)
        if rec.status is JobStatus.CANCELLED:
            raise LeaseLostError(job_id, LeaseLostReason.CANCELLED)
        if rec.status in TERMINAL_STATUSES:
            raise LeaseLostError(job_id, LeaseLostReason.FINISHED)
        if rec.assigned_worker_id != worker_id:
            raise LeaseLostError(job_id, LeaseLostReason.NOT_OWNER)
        if rec.status is not JobStatus.RUNNING or rec.lease_token != token:
            raise LeaseLostError(job_id, LeaseLostReason.SUPERSEDED)
        assert rec.lease_expires_at is not None
        if rec.lease_expires_at <= self.s.now:
            raise LeaseLostError(job_id, LeaseLostReason.EXPIRED)
        return rec

    def _replay(self, job_id: UUID, token: UUID, kind: str) -> FinishOutcome | None:
        fin = self.s.finishes.get(job_id)
        if fin and fin.kind == kind and fin.fingerprint == lease_token_fingerprint(token):
            return FinishOutcome(
                self.s.jobs[job_id], replayed=True, next_attempt_at=fin.next_attempt_at
            )
        return None

    async def renew_lease(self, job_id, *, worker_id, lease_token, lease):
        rec = self._check_lease(job_id, worker_id, lease_token)
        exp = self.s.now + lease.duration
        self.s.jobs[job_id] = replace(rec, lease_expires_at=exp)
        return exp

    async def complete(self, job_id, *, worker_id, lease_token, result):
        if (out := self._replay(job_id, lease_token, "complete")) is not None:
            return out
        rec = self._check_lease(job_id, worker_id, lease_token)
        gated = requires_approval(rec.payload)
        rec = replace(
            rec,
            status=JobStatus.WAITING_APPROVAL if gated else JobStatus.COMPLETED,
            result=result,
            lease_token=None,
            lease_expires_at=None,
            completed_at=None if gated else self.s.now,
            updated_at=self.s.now,
        )
        self.s.jobs[job_id] = rec
        fp = lease_token_fingerprint(lease_token)
        self.s.finishes[job_id] = _Finish(fp, "complete", None)
        self._event(job_id, "approval_requested" if gated else "completed", lease_token_sha256=fp)
        return FinishOutcome(rec, replayed=False)

    async def fail(self, job_id, *, worker_id, lease_token, error, retryable, retry: RetryPolicy):
        if (out := self._replay(job_id, lease_token, "fail")) is not None:
            return out
        rec = self._check_lease(job_id, worker_id, lease_token)
        trigger = resolve_failure(
            attempts=rec.attempts,
            max_attempts=rec.max_attempts,
            retryable=retryable,
            deadline_passed=rec.deadline_at is not None and rec.deadline_at <= self.s.now,
        )
        nxt = None
        common = {"error": error, "lease_token": None, "lease_expires_at": None}
        if trigger is JobTrigger.FAIL_RETRY:
            nxt = self.s.now + retry.delay_for(rec.attempts)
            rec = replace(rec, status=JobStatus.QUEUED, scheduled_at=nxt, **common)
        else:
            rec = replace(rec, status=JobStatus.FAILED, completed_at=self.s.now, **common)
        self.s.jobs[job_id] = rec
        fp = lease_token_fingerprint(lease_token)
        self.s.finishes[job_id] = _Finish(fp, "fail", nxt)
        self._event(job_id, trigger.value, lease_token_sha256=fp)
        return FinishOutcome(rec, replayed=False, next_attempt_at=nxt)

    async def cancel(self, job_id, *, user_id, reason):
        rec = await self.get(job_id, user_id=user_id)
        if rec is None:
            raise NotFoundError
        if rec.status in TERMINAL_STATUSES:
            raise InvalidJobTransitionError(job_id, rec.status, JobTrigger.CANCEL)
        rec = replace(
            rec,
            status=JobStatus.CANCELLED,
            lease_token=None,
            lease_expires_at=None,
            completed_at=self.s.now,
            updated_at=self.s.now,
        )
        self.s.jobs[job_id] = rec
        self._event(job_id, "cancelled", reason=reason)
        return rec

    async def decide(self, job_id, *, user_id, approved, subject_sha256, note):
        rec = await self.get(job_id, user_id=user_id)
        if rec is None:
            raise NotFoundError
        if rec.status is not JobStatus.WAITING_APPROVAL:
            if self.s.decisions.get(job_id) == (approved, subject_sha256):
                return rec
            trigger = JobTrigger.APPROVE if approved else JobTrigger.REJECT
            raise InvalidJobTransitionError(job_id, rec.status, trigger)
        if result_digest(rec.result) != subject_sha256:
            raise ApprovalMismatchError
        self.s.decisions[job_id] = (approved, subject_sha256)
        status = JobStatus.COMPLETED if approved else JobStatus.REJECTED
        rec = replace(rec, status=status, completed_at=self.s.now, updated_at=self.s.now)
        self.s.jobs[job_id] = rec
        self._event(job_id, "approved" if approved else "rejected")
        return rec

    async def recover_expired(self, *, retry, limit=100):
        self.s.recover_calls += 1
        report = RecoveryReport()
        for rec in list(self.s.jobs.values()):
            if (
                rec.status is JobStatus.RUNNING
                and rec.lease_expires_at
                and rec.lease_expires_at <= self.s.now
            ):
                trigger = resolve_failure(
                    attempts=rec.attempts,
                    max_attempts=rec.max_attempts,
                    retryable=True,
                    deadline_passed=False,
                    lease_expired=True,
                )
                status = (
                    JobStatus.QUEUED
                    if trigger is JobTrigger.LEASE_EXPIRED_RETRY
                    else JobStatus.FAILED
                )
                self.s.jobs[rec.id] = replace(
                    rec, status=status, lease_token=None, lease_expires_at=None
                )
                report.job_ids.append(rec.id)
        return report


class FakeEvents:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def list_for_job(self, job_id, *, user_id):
        return []


class FakeArtifacts:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def list_for_job(self, job_id, *, user_id):
        rec = self.s.jobs.get(job_id)
        if rec is None or rec.user_id != user_id:
            raise NotFoundError
        return [
            ArtifactRecord(id=uuid.uuid4(), job_id=job_id, created_at=self.s.now, **a)
            for a in (rec.result or {}).get("artifacts", [])
        ]


class FakeHealth:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def ping(self):
        return self.s.db_up


@dataclass
class FakeRepositories:
    users: Any
    workers: FakeWorkers
    worker_tokens: FakeWorkerTokens
    jobs: FakeJobs
    job_events: FakeEvents
    artifacts: FakeArtifacts
    health: FakeHealth


def fake_factory(store: FakeStore) -> Callable[[], Any]:
    @asynccontextmanager
    async def factory() -> AsyncIterator[FakeRepositories]:
        if not store.db_up:
            raise DatabaseUnavailableError("down")
        yield FakeRepositories(
            users=None,
            workers=FakeWorkers(store),
            worker_tokens=FakeWorkerTokens(store),
            jobs=FakeJobs(store),
            job_events=FakeEvents(store),
            artifacts=FakeArtifacts(store),
            health=FakeHealth(store),
        )

    return factory


# ---------------------------------------------------------------- fixtures


@pytest.fixture
def admin_token() -> str:
    return generate_token(Role.ADMIN)


@pytest.fixture
def settings(admin_token: str) -> Settings:
    return Settings(
        token_pepper=PEPPER,
        admin_token_hash=hash_token(admin_token, PEPPER.encode()),
        admin_user_id=ADMIN_USER_ID,
    )


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> FakeStore:
    s = FakeStore()
    # Host clock used for display fields follows the fake database clock.
    monkeypatch.setattr(mappers, "utcnow", lambda: s.now)
    return s


@pytest.fixture
def other_user_id() -> UUID:
    return OTHER_USER_ID


@pytest.fixture
def repo_factory(store: FakeStore) -> Callable[[], Any]:
    return fake_factory(store)


@pytest.fixture
def client(settings: Settings, store: FakeStore) -> TestClient:
    app = create_app(settings=settings, repository_factory=fake_factory(store))
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def admin(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


@dataclass(frozen=True)
class WorkerCred:
    id: UUID
    token: str
    user_id: UUID

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@pytest.fixture
def make_worker(store: FakeStore) -> Callable[..., WorkerCred]:
    def make(
        *,
        user_id: UUID = ADMIN_USER_ID,
        capabilities: frozenset[Capability] = frozenset({Capability.ECHO}),
        ttl: timedelta = timedelta(days=90),
    ) -> WorkerCred:
        token = generate_token(Role.WORKER)
        rec = WorkerRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            name="w",
            capabilities=capabilities,
            enabled=True,
            last_heartbeat=None,
            created_at=store.now,
            updated_at=store.now,
        )
        store.workers[rec.id] = rec
        store.tokens[hash_token(token, PEPPER.encode())] = _Token(
            uuid.uuid4(), rec.id, store.now + ttl
        )
        return WorkerCred(rec.id, token, user_id)

    return make


@pytest.fixture
def worker(make_worker: Callable[..., WorkerCred]) -> WorkerCred:
    return make_worker()


@pytest.fixture
def create_echo(client: TestClient, admin: dict[str, str]) -> Callable[..., dict[str, Any]]:
    def create(message: str = "hola", **extra: Any) -> dict[str, Any]:
        body = {"type": JobType.ECHO.value, "payload": {"message": message}, **extra}
        resp = client.post("/api/v1/jobs", json=body, headers=admin)
        assert resp.status_code in (200, 201), resp.text
        return resp.json()

    return create
