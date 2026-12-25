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
    QuizAttemptRecord,
    QuizEventRow,
    QuizQuestionRow,
    QuizResultRow,
    QuizRunRecord,
    QuizTargetRecord,
    QuizUserDefaultsRecord,
    RecoveryReport,
    SessionIdentity,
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
from ponki_contracts.quizzes import EvaluationStatus, ExecutionStatus, MoodleConnectionStatus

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
    sessions: list[dict[str, Any]] = field(default_factory=list)
    jobs: dict[UUID, JobRecord] = field(default_factory=dict)
    events: list[tuple[UUID, str, dict[str, Any]]] = field(default_factory=list)
    finishes: dict[UUID, _Finish] = field(default_factory=dict)
    decisions: dict[UUID, tuple[bool, str]] = field(default_factory=dict)
    recover_calls: int = 0
    quiz_targets: dict[tuple[UUID, str], QuizTargetRecord] = field(default_factory=dict)
    quiz_user_defaults: dict[UUID, QuizUserDefaultsRecord] = field(default_factory=dict)
    quiz_runs: dict[UUID, QuizRunRecord] = field(default_factory=dict)
    quiz_attempts: dict[tuple[UUID, int], QuizAttemptRecord] = field(default_factory=dict)
    quiz_questions: dict[tuple[UUID, str], QuizQuestionRow] = field(default_factory=dict)
    quiz_results: dict[tuple[UUID, str], QuizResultRow] = field(default_factory=dict)
    quiz_events: dict[tuple[UUID, str], QuizEventRow] = field(default_factory=dict)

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


class FakeSessions:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def create_code(self, *, user_id, code_hash, ttl):
        for row in self.s.sessions:
            if row["user_id"] == user_id and not row["token"]:
                row["revoked"] = True
        expires = self.s.now + ttl
        self.s.sessions.append(
            {
                "id": uuid.uuid4(),
                "user_id": user_id,
                "code": code_hash,
                "code_expires": expires,
                "token": None,
                "expires": None,
                "revoked": False,
            }
        )
        return expires

    async def redeem(self, code_hash, *, token_hash, ttl):
        for row in self.s.sessions:
            if row["code"] == code_hash and not row["token"] and not row["revoked"]:
                if row["code_expires"] <= self.s.now:
                    return None
                row["token"], row["expires"] = token_hash, self.s.now + ttl
                return row["expires"]
        return None

    def _active(self, row):
        return row["token"] and not row["revoked"] and row["expires"] > self.s.now

    async def resolve(self, token_hash):
        for row in self.s.sessions:
            if row["token"] == token_hash and self._active(row):
                return SessionIdentity(row["id"], row["user_id"])
        return None

    async def revoke(self, session_id, *, user_id):
        found = [r for r in self.s.sessions if r["id"] == session_id and self._active(r)]
        for row in found:
            row["revoked"] = True
        return len(found)

    async def revoke_all(self, *, user_id):
        count = sum(bool(self._active(r)) for r in self.s.sessions)
        for row in self.s.sessions:
            row["revoked"] = True
        return count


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


class FakeQuizzes:
    def __init__(self, s: FakeStore) -> None:
        self.s = s

    async def upsert_target(
        self,
        *,
        user_id,
        slug,
        label,
        base_url,
        allowed_hosts,
        auth_mode,
        enabled,
        notes,
        worker_id=None,
        account_label=None,
        is_default=False,
    ):
        if is_default:
            for key, other in list(self.s.quiz_targets.items()):
                if (
                    key[0] == user_id
                    and other.base_url == base_url
                    and other.slug != slug
                    and other.is_default
                ):
                    self.s.quiz_targets[key] = replace(
                        other, is_default=False, updated_at=self.s.now
                    )
        existing = self.s.quiz_targets.get((user_id, slug))
        rec = QuizTargetRecord(
            id=existing.id if existing else uuid.uuid4(),
            user_id=user_id,
            worker_id=worker_id,
            slug=slug,
            label=label,
            account_label=account_label,
            base_url=base_url,
            allowed_hosts=list(allowed_hosts),
            auth_mode=auth_mode,
            is_default=is_default,
            connection_status=existing.connection_status
            if existing
            else MoodleConnectionStatus.DISCONNECTED,
            status_detail=existing.status_detail if existing else None,
            last_verified_at=existing.last_verified_at if existing else None,
            enabled=enabled,
            notes=notes,
            created_at=existing.created_at if existing else self.s.now,
            updated_at=self.s.now,
        )
        self.s.quiz_targets[(user_id, slug)] = rec
        return rec

    async def update_target_status(
        self, slug, *, user_id, connection_status, status_detail, last_verified_at
    ):
        existing = self.s.quiz_targets.get((user_id, slug))
        if existing is None:
            raise NotFoundError(f"quiz target {slug!r} not found")
        rec = replace(
            existing,
            connection_status=connection_status,
            status_detail=status_detail,
            last_verified_at=last_verified_at or existing.last_verified_at,
            updated_at=self.s.now,
        )
        self.s.quiz_targets[(user_id, slug)] = rec
        return rec

    async def get_target_by_slug(self, slug, *, user_id):
        return self.s.quiz_targets.get((user_id, slug))

    async def list_targets(self, *, user_id):
        return sorted(
            (t for (uid, _), t in self.s.quiz_targets.items() if uid == user_id),
            key=lambda t: t.slug,
        )

    async def get_user_defaults(self, *, user_id):
        return self.s.quiz_user_defaults.get(user_id)

    async def upsert_user_defaults(
        self, *, user_id, default_target, mode, engine, provider, model, config
    ):
        rec = QuizUserDefaultsRecord(
            user_id=user_id,
            default_target=default_target,
            mode=mode,
            engine=engine,
            provider=provider,
            model=model,
            config=dict(config),
            updated_at=self.s.now,
        )
        self.s.quiz_user_defaults[user_id] = rec
        return rec

    async def find_run_by_moodle_attempt(self, *, user_id, target_id, moodle_attempt_id):
        candidates = [
            r
            for r in self.s.quiz_runs.values()
            if r.user_id == user_id and r.target_id == target_id
        ]
        candidates.sort(key=lambda r: r.created_at, reverse=True)
        for run in candidates:
            if run.config.get("requested_attempt_id") == moodle_attempt_id:
                return run
            for (rid, _), att in self.s.quiz_attempts.items():
                if rid == run.id and att.moodle_attempt_id == moodle_attempt_id:
                    return run
        return None

    async def create_run(
        self,
        *,
        user_id,
        target_id,
        target_slug,
        quiz_id,
        mode,
        engine,
        provider,
        model,
        config,
        job_id=None,
    ):
        rec = QuizRunRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            job_id=job_id,
            target_id=target_id,
            target_slug=target_slug,
            quiz_id=quiz_id,
            mode=mode,
            engine=engine,
            provider=provider,
            model=model,
            config=dict(config),
            execution_status=ExecutionStatus.PENDING,
            evaluation_status=EvaluationStatus.PENDING,
            progress={},
            metrics={},
            error_message=None,
            started_at=None,
            finished_at=None,
            graded_at=None,
            created_at=self.s.now,
            updated_at=self.s.now,
        )
        self.s.quiz_runs[rec.id] = rec
        return rec

    async def attach_job(self, run_id, *, user_id, job_id):
        rec = self.s.quiz_runs.get(run_id)
        if rec is None or rec.user_id != user_id:
            raise NotFoundError
        updated = replace(rec, job_id=job_id, updated_at=self.s.now)
        self.s.quiz_runs[run_id] = updated
        return updated

    async def get_run(self, run_id, *, user_id):
        rec = self.s.quiz_runs.get(run_id)
        return rec if rec and rec.user_id == user_id else None

    async def list_runs(
        self,
        *,
        user_id,
        target_slug=None,
        quiz_id=None,
        mode=None,
        provider=None,
        execution_status=None,
        evaluation_status=None,
        limit=50,
    ):
        items = [r for r in self.s.quiz_runs.values() if r.user_id == user_id]
        if target_slug:
            items = [r for r in items if r.target_slug == target_slug]
        if quiz_id:
            items = [r for r in items if r.quiz_id == quiz_id]
        if mode:
            items = [r for r in items if r.mode is mode]
        if provider:
            items = [r for r in items if r.provider == provider]
        if execution_status:
            items = [r for r in items if r.execution_status is execution_status]
        if evaluation_status:
            items = [r for r in items if r.evaluation_status is evaluation_status]
        items.sort(key=lambda r: (r.created_at, r.id), reverse=True)
        return items[:limit]

    async def cancel_run(self, run_id, *, user_id, reason):
        rec = await self.get_run(run_id, user_id=user_id)
        if rec is None:
            raise NotFoundError
        if rec.execution_status in (ExecutionStatus.PENDING, ExecutionStatus.RUNNING):
            rec = replace(
                rec,
                execution_status=ExecutionStatus.CANCELLED,
                error_message=reason or rec.error_message,
                finished_at=rec.finished_at or self.s.now,
                updated_at=self.s.now,
            )
            self.s.quiz_runs[run_id] = rec
        return rec

    async def list_attempts(self, run_id, *, user_id):
        if await self.get_run(run_id, user_id=user_id) is None:
            raise NotFoundError
        return sorted(
            (a for (rid, _), a in self.s.quiz_attempts.items() if rid == run_id),
            key=lambda a: a.attempt_number,
        )

    async def list_questions(self, run_id, *, user_id):
        if await self.get_run(run_id, user_id=user_id) is None:
            raise NotFoundError
        return sorted(
            (q for (rid, _), q in self.s.quiz_questions.items() if rid == run_id),
            key=lambda q: q.question_index,
        )

    async def list_results(self, run_id, *, user_id):
        if await self.get_run(run_id, user_id=user_id) is None:
            raise NotFoundError
        return sorted(
            (r for (rid, _), r in self.s.quiz_results.items() if rid == run_id),
            key=lambda r: r.question_index,
        )

    async def list_events(self, run_id, *, user_id, limit=200):
        if await self.get_run(run_id, user_id=user_id) is None:
            raise NotFoundError
        rows = sorted(
            (e for (rid, _), e in self.s.quiz_events.items() if rid == run_id),
            key=lambda e: (e.created_at, e.id),
        )
        return rows[:limit]

    async def worker_sync(
        self,
        run_id,
        *,
        user_id,
        attempt_number,
        moodle_attempt_id,
        execution_status,
        evaluation_status,
        progress,
        metrics,
        error_message,
        questions,
        results,
        events,
        raw_score,
        max_score,
    ):
        rec = await self.get_run(run_id, user_id=user_id)
        if rec is None:
            raise NotFoundError
        next_exec = execution_status or rec.execution_status
        next_eval = evaluation_status or rec.evaluation_status
        att_key = (run_id, attempt_number)
        prev_att = self.s.quiz_attempts.get(att_key)
        att = QuizAttemptRecord(
            id=prev_att.id if prev_att else uuid.uuid4(),
            run_id=run_id,
            attempt_number=attempt_number,
            moodle_attempt_id=moodle_attempt_id
            or (prev_att.moodle_attempt_id if prev_att else None),
            execution_status=next_exec,
            evaluation_status=next_eval,
            raw_score=raw_score
            if raw_score is not None
            else (prev_att.raw_score if prev_att else None),
            max_score=max_score
            if max_score is not None
            else (prev_att.max_score if prev_att else None),
            started_at=prev_att.started_at if prev_att else self.s.now,
            finished_at=self.s.now
            if next_exec
            in (
                ExecutionStatus.COMPLETED,
                ExecutionStatus.PARTIALLY_COMPLETED,
                ExecutionStatus.FAILED,
                ExecutionStatus.CANCELLED,
            )
            else None,
            graded_at=self.s.now
            if next_eval in (EvaluationStatus.PARTIALLY_GRADED, EvaluationStatus.GRADED)
            else None,
            created_at=prev_att.created_at if prev_att else self.s.now,
            updated_at=self.s.now,
        )
        self.s.quiz_attempts[att_key] = att
        for q in questions:
            prev_q = self.s.quiz_questions.get((run_id, q.question_id))
            self.s.quiz_questions[(run_id, q.question_id)] = QuizQuestionRow(
                id=prev_q.id if prev_q else uuid.uuid4(),
                run_id=run_id,
                attempt_id=att.id,
                question_id=q.question_id,
                question_key=q.question_key,
                question_index=q.question_index,
                question_type=q.question_type,
                content=[b.model_dump(mode="json") for b in q.content],
                options=[o.model_dump(mode="json") for o in q.options],
                has_images=q.has_images,
                remaining_ms=q.remaining_ms,
                metadata=dict(q.metadata),
                created_at=prev_q.created_at if prev_q else self.s.now,
            )
        for r in results:
            prev_r = self.s.quiz_results.get((run_id, r.question_id))
            self.s.quiz_results[(run_id, r.question_id)] = QuizResultRow(
                id=prev_r.id if prev_r else uuid.uuid4(),
                run_id=run_id,
                attempt_id=att.id,
                question_id=r.question_id,
                question_key=r.question_key,
                question_index=r.question_index,
                question_type=r.question_type,
                is_visual=r.is_visual,
                provider=r.provider,
                model=r.model,
                raw_response=r.raw_response
                if r.raw_response is not None
                else (prev_r.raw_response if prev_r else None),
                selected=list(r.selected),
                selected_option_keys=list(r.selected_option_keys),
                answer_text=r.answer_text
                if r.answer_text is not None
                else (prev_r.answer_text if prev_r else None),
                answer_fields=dict(r.answer_fields),
                extraction_ms=r.extraction_ms,
                download_ms=r.download_ms,
                processing_ms=r.processing_ms,
                serialization_ms=r.serialization_ms,
                prompt_build_ms=r.prompt_build_ms,
                inference_ms=r.inference_ms,
                validation_ms=r.validation_ms,
                submission_ms=r.submission_ms,
                total_ms=r.total_ms,
                status=r.status,
                error_code=r.error_code,
                error_message=r.error_message,
                input_tokens=r.input_tokens,
                output_tokens=r.output_tokens,
                image_tokens=r.image_tokens,
                estimated_cost_usd=r.estimated_cost_usd,
                cost_source=r.cost_source,
                mcp_calls=r.mcp_calls,
                image_count=r.image_count,
                image_bytes=r.image_bytes,
                cache_hits=r.cache_hits,
                cache_misses=r.cache_misses,
                correct=r.correct
                if r.correct is not None
                else (prev_r.correct if prev_r else None),
                score=r.score if r.score is not None else (prev_r.score if prev_r else None),
                max_score=r.max_score
                if r.max_score is not None
                else (prev_r.max_score if prev_r else None),
                correct_answer=r.correct_answer
                if r.correct_answer is not None
                else (prev_r.correct_answer if prev_r else None),
                grading_source=r.grading_source or (prev_r.grading_source if prev_r else None),
                grading_note=r.grading_note
                if r.grading_note is not None
                else (prev_r.grading_note if prev_r else None),
                graded_at=r.graded_at or (prev_r.graded_at if prev_r else None),
                created_at=prev_r.created_at if prev_r else self.s.now,
                updated_at=self.s.now,
            )
        e_count = 0
        for ev in events:
            key = (run_id, ev.event_uid)
            if key not in self.s.quiz_events:
                self.s.quiz_events[key] = QuizEventRow(
                    id=uuid.uuid4(),
                    run_id=run_id,
                    event_uid=ev.event_uid,
                    event_type=ev.event_type,
                    payload=dict(ev.payload),
                    created_at=ev.occurred_at or self.s.now,
                )
                e_count += 1
        updated = replace(
            rec,
            execution_status=next_exec,
            evaluation_status=next_eval,
            progress=progress if progress is not None else rec.progress,
            metrics=metrics if metrics is not None else rec.metrics,
            error_message=error_message if error_message is not None else rec.error_message,
            started_at=rec.started_at
            or (self.s.now if next_exec is ExecutionStatus.RUNNING else None),
            finished_at=rec.finished_at
            or (
                self.s.now
                if next_exec
                in (
                    ExecutionStatus.COMPLETED,
                    ExecutionStatus.PARTIALLY_COMPLETED,
                    ExecutionStatus.FAILED,
                    ExecutionStatus.CANCELLED,
                )
                else None
            ),
            graded_at=self.s.now
            if next_eval in (EvaluationStatus.PARTIALLY_GRADED, EvaluationStatus.GRADED)
            else rec.graded_at,
            updated_at=self.s.now,
        )
        self.s.quiz_runs[run_id] = updated
        return updated, len(questions), len(results), e_count

    async def apply_grades(self, run_id, *, user_id, updates, source, evaluation_status, metrics):
        rec = await self.get_run(run_id, user_id=user_id)
        if rec is None:
            raise NotFoundError
        for item in updates:
            key = (run_id, item["question_id"])
            existing = self.s.quiz_results.get(key)
            if existing is None:
                continue
            self.s.quiz_results[key] = replace(
                existing,
                correct=item["correct"],
                score=item["score"],
                max_score=item.get("max_score")
                if item.get("max_score") is not None
                else existing.max_score,
                correct_answer=item["correct_answer"]
                if item.get("correct_answer") is not None
                else existing.correct_answer,
                grading_source=source,
                grading_note=item.get("note")
                if item.get("note") is not None
                else existing.grading_note,
                graded_at=self.s.now,
                updated_at=self.s.now,
            )
        updated = replace(
            rec,
            evaluation_status=evaluation_status,
            metrics=dict(metrics),
            graded_at=self.s.now
            if evaluation_status in (EvaluationStatus.PARTIALLY_GRADED, EvaluationStatus.GRADED)
            else rec.graded_at,
            updated_at=self.s.now,
        )
        self.s.quiz_runs[run_id] = updated
        return updated


@dataclass
class FakeRepositories:
    users: Any
    workers: FakeWorkers
    worker_tokens: FakeWorkerTokens
    sessions: FakeSessions
    jobs: FakeJobs
    job_events: FakeEvents
    artifacts: FakeArtifacts
    quizzes: FakeQuizzes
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
            sessions=FakeSessions(store),
            jobs=FakeJobs(store),
            job_events=FakeEvents(store),
            artifacts=FakeArtifacts(store),
            quizzes=FakeQuizzes(store),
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
