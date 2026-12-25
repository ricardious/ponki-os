"""Repository interfaces implemented by the PostgreSQL (asyncpg) workstream.

Rules every implementation must honour (see docs/DATABASE.md and docs/CONTRACTS.md):

* Each method is **atomic**: it opens and commits its own transaction on the connection it
  was constructed with. State change + ``job_events`` row are written in the same transaction.
* SQL is parametrised (``$1``…). No string interpolation of values.
* All "now" comparisons use the database clock (``now()``), never the API host clock.
* Ownership is enforced in SQL (``WHERE user_id = $n`` / ``assigned_worker_id = $n``).
  A row owned by somebody else is reported as :class:`NotFoundError`.
* Mutations bound to a lease check ``status = 'RUNNING' AND assigned_worker_id = $w AND
  lease_token = $t AND lease_expires_at > now()`` and verify the affected row count.
* No caching. In Cloudflare the binding used must have Hyperdrive caching disabled.
"""

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from ponki_api.repositories.records import (
    ArtifactRecord,
    CreateJobOutcome,
    FinishOutcome,
    JobEventRecord,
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
    UserRecord,
    WorkerIdentity,
    WorkerRecord,
)
from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import JobStatus, LeasePolicy, RetryPolicy
from ponki_contracts.quizzes import (
    EvaluationStatus,
    ExecutionStatus,
    GradingSource,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuizEngine,
    QuizEventIn,
    QuizMode,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)


class ConnectionProvider(Protocol):
    """Yields an asyncpg connection for the duration of one request/unit of work.

    * CPython (uvicorn, tests): backed by an ``asyncpg`` pool.
    * Cloudflare Workers: a fresh ``asyncpg.connect(...)`` per request to the Hyperdrive
      binding (Hyperdrive pools to the origin); closed in ``finally``. Never share a
      connection across requests.
    """

    def acquire(self) -> AbstractAsyncContextManager[Any]: ...


class UserRepository(Protocol):
    async def get(self, user_id: UUID) -> UserRecord | None: ...

    async def get_by_email(self, email: str) -> UserRecord | None:
        """``email`` is compared normalised (lower-cased, trimmed)."""
        ...


class WorkerRepository(Protocol):
    async def create_with_token(
        self,
        *,
        user_id: UUID,
        name: str,
        capabilities: frozenset[Capability],
        token_hash: str,
        token_ttl: timedelta,
    ) -> tuple[WorkerRecord, datetime]:
        """Insert worker + its first token in one transaction.

        Returns the worker and the token ``expires_at`` (``now() + token_ttl``).
        """
        ...

    async def get(self, worker_id: UUID, *, user_id: UUID) -> WorkerRecord | None: ...

    async def list(self, *, user_id: UUID) -> Sequence[WorkerRecord]: ...

    async def touch_heartbeat(self, worker_id: UUID) -> datetime:
        """Set ``last_heartbeat = now()`` and return it. Does **not** renew job leases."""
        ...

    async def set_enabled(self, worker_id: UUID, *, user_id: UUID, enabled: bool) -> None: ...

    async def count_online(self, *, user_id: UUID, window: timedelta) -> int: ...


class WorkerTokenRepository(Protocol):
    async def resolve(self, token_hash: str) -> WorkerIdentity | None:
        """Return identity only if token is unrevoked, unexpired and the worker enabled."""
        ...

    async def revoke(self, token_id: UUID) -> None: ...

    async def revoke_all_for_worker(self, worker_id: UUID) -> int: ...


class SessionRepository(Protocol):
    """Dashboard sign-in (ADR-0029). Only keyed hashes of codes and tokens get here."""

    async def create_code(self, *, user_id: UUID, code_hash: str, ttl: timedelta) -> datetime:
        """Store a login code, voiding earlier unused ones. Returns its expiry."""
        ...

    async def redeem(self, code_hash: str, *, token_hash: str, ttl: timedelta) -> datetime | None:
        """Atomically turn an unused, unexpired code into a session; ``None`` otherwise."""
        ...

    async def resolve(self, token_hash: str) -> SessionIdentity | None: ...

    async def revoke(self, session_id: UUID, *, user_id: UUID) -> int: ...

    async def revoke_all(self, *, user_id: UUID) -> int:
        """Close every session and void unused codes. Returns how many sessions closed."""
        ...


class JobRepository(Protocol):
    async def create(self, job: NewJob) -> CreateJobOutcome:
        """Insert QUEUED job + ``created`` event.

        With an ``idempotency_key`` already used by the same user: return the existing job
        (``created=False``) if type, payload, priority, max_attempts, scheduled_at and
        deadline_at are equal, else raise :class:`IdempotencyConflictError`. Must be safe
        under concurrent identical requests (rely on the UNIQUE constraint, not a pre-read).
        """
        ...

    async def get(self, job_id: UUID, *, user_id: UUID) -> JobRecord | None: ...

    async def list(
        self,
        *,
        user_id: UUID,
        status: JobStatus | None,
        limit: int,
        cursor: str | None,
    ) -> JobPage: ...

    async def count_by_status(self, *, user_id: UUID) -> dict[JobStatus, int]: ...

    async def claim(
        self,
        *,
        worker: WorkerIdentity,
        job_types: frozenset[JobType] | None,
        lease: LeasePolicy,
    ) -> JobRecord | None:
        """Atomically acquire one job in a single transaction on one connection.

        Candidate: ``user_id = worker.user_id``, ``status = 'QUEUED'``,
        ``scheduled_at <= now()``, ``deadline_at IS NULL OR deadline_at > now()``,
        ``attempts < max_attempts``, ``required_capabilities <@ worker.capabilities``,
        type in ``job_types`` if given; ``ORDER BY priority DESC, scheduled_at, created_at,
        id LIMIT 1 FOR UPDATE SKIP LOCKED``. Then set RUNNING, ``attempts + 1``,
        ``assigned_worker_id``, new random ``lease_token``, ``lease_expires_at = now() +
        lease.duration``; write ``claimed`` event (metadata: attempt). Returns ``None`` if no
        candidate.
        """
        ...

    async def renew_lease(
        self, job_id: UUID, *, worker_id: UUID, lease_token: UUID, lease: LeasePolicy
    ) -> datetime:
        """Extend a valid lease to ``now() + lease.duration``. No event row (too noisy).

        Raises :class:`LeaseLostError` with the precise reason otherwise.
        """
        ...

    async def complete(
        self,
        job_id: UUID,
        *,
        worker_id: UUID,
        lease_token: UUID,
        result: dict[str, Any],
    ) -> FinishOutcome:
        """RUNNING -> COMPLETED; clears lease, sets ``completed_at``; ``completed`` event
        storing ``lease_token_sha256`` in metadata. A repeat with the same lease token on an
        already finished job returns ``replayed=True`` without modifying the row.

        If the stored payload has ``requires_approval = true`` the target is WAITING_APPROVAL
        (``completed_at`` stays NULL, ``approval_requested`` event). ``result["artifacts"]``
        is inserted into ``artifacts`` in the same statement.
        """
        ...

    async def fail(
        self,
        job_id: UUID,
        *,
        worker_id: UUID,
        lease_token: UUID,
        error: dict[str, Any],
        retryable: bool,
        retry: RetryPolicy,
    ) -> FinishOutcome:
        """Apply :func:`ponki_contracts.lifecycle.resolve_failure`.

        Retry -> QUEUED with ``scheduled_at = now() + retry.delay_for(attempts)``, lease
        cleared, ``retry_scheduled`` event. Final -> FAILED, ``failed`` event. Replays with
        the same lease token are idempotent (``replayed=True``).
        """
        ...

    async def cancel(self, job_id: UUID, *, user_id: UUID, reason: str | None) -> JobRecord:
        """QUEUED|RUNNING|WAITING_APPROVAL -> CANCELLED, lease invalidated, ``cancelled`` event.

        Terminal job -> :class:`InvalidJobTransitionError`. Unknown/foreign -> NotFoundError.
        """
        ...

    async def decide(
        self,
        job_id: UUID,
        *,
        user_id: UUID,
        approved: bool,
        subject_sha256: str,
        note: str | None,
    ) -> JobRecord:
        """WAITING_APPROVAL -> COMPLETED | REJECTED plus one ``approvals`` row and its event.

        ``subject_sha256`` must equal ``result_digest(result)``, else
        :class:`ApprovalMismatchError`. The same decision on the same version is idempotent;
        anything else outside WAITING_APPROVAL -> :class:`InvalidJobTransitionError`.
        """
        ...

    async def recover_expired(self, *, retry: RetryPolicy, limit: int = 100) -> RecoveryReport:
        """Sweep (SKIP LOCKED) RUNNING jobs with ``lease_expires_at <= now()`` and
        QUEUED/RUNNING jobs past ``deadline_at``; apply ``resolve_failure(lease_expired=True)``
        or ``DEADLINE_EXCEEDED``. Invoked opportunistically before ``claim`` and by Cron.
        """
        ...


class JobEventRepository(Protocol):
    async def list_for_job(self, job_id: UUID, *, user_id: UUID) -> Sequence[JobEventRecord]: ...


class ArtifactRepository(Protocol):
    async def list_for_job(self, job_id: UUID, *, user_id: UUID) -> Sequence[ArtifactRecord]:
        """Ordered by name. Unknown or foreign job -> :class:`NotFoundError`."""
        ...


class HealthRepository(Protocol):
    async def ping(self) -> bool:
        """``SELECT 1``; False on any connection error (never raises)."""
        ...


class QuizRepository(Protocol):
    async def upsert_target(
        self,
        *,
        user_id: UUID,
        slug: str,
        label: str,
        base_url: str,
        allowed_hosts: list[str],
        auth_mode: MoodleAuthMode,
        enabled: bool,
        notes: str | None,
        worker_id: UUID | None = None,
        account_label: str | None = None,
        is_default: bool = False,
    ) -> QuizTargetRecord: ...

    async def update_target_status(
        self,
        slug: str,
        *,
        user_id: UUID,
        connection_status: MoodleConnectionStatus,
        status_detail: str | None,
        last_verified_at: datetime | None,
    ) -> QuizTargetRecord: ...

    async def get_target_by_slug(self, slug: str, *, user_id: UUID) -> QuizTargetRecord | None: ...

    async def list_targets(self, *, user_id: UUID) -> Sequence[QuizTargetRecord]: ...

    async def get_user_defaults(self, *, user_id: UUID) -> QuizUserDefaultsRecord | None: ...

    async def upsert_user_defaults(
        self,
        *,
        user_id: UUID,
        default_target: str | None,
        mode: QuizMode,
        engine: QuizEngine,
        provider: str,
        model: str,
        config: dict[str, Any],
    ) -> QuizUserDefaultsRecord: ...

    async def find_run_by_moodle_attempt(
        self,
        *,
        user_id: UUID,
        target_id: UUID,
        moodle_attempt_id: str,
    ) -> QuizRunRecord | None: ...

    async def create_run(
        self,
        *,
        user_id: UUID,
        target_id: UUID,
        target_slug: str,
        quiz_id: str,
        mode: QuizMode,
        engine: QuizEngine,
        provider: str,
        model: str,
        config: dict[str, Any],
        job_id: UUID | None = None,
    ) -> QuizRunRecord: ...

    async def attach_job(self, run_id: UUID, *, user_id: UUID, job_id: UUID) -> QuizRunRecord: ...

    async def get_run(self, run_id: UUID, *, user_id: UUID) -> QuizRunRecord | None: ...

    async def list_runs(
        self,
        *,
        user_id: UUID,
        target_slug: str | None = None,
        quiz_id: str | None = None,
        mode: QuizMode | None = None,
        provider: str | None = None,
        execution_status: ExecutionStatus | None = None,
        evaluation_status: EvaluationStatus | None = None,
        limit: int = 50,
    ) -> Sequence[QuizRunRecord]: ...

    async def cancel_run(
        self, run_id: UUID, *, user_id: UUID, reason: str | None
    ) -> QuizRunRecord: ...

    async def list_attempts(
        self, run_id: UUID, *, user_id: UUID
    ) -> Sequence[QuizAttemptRecord]: ...

    async def list_questions(self, run_id: UUID, *, user_id: UUID) -> Sequence[QuizQuestionRow]: ...

    async def list_results(self, run_id: UUID, *, user_id: UUID) -> Sequence[QuizResultRow]: ...

    async def list_events(
        self, run_id: UUID, *, user_id: UUID, limit: int = 200
    ) -> Sequence[QuizEventRow]: ...

    async def worker_sync(
        self,
        run_id: UUID,
        *,
        user_id: UUID,
        attempt_number: int,
        moodle_attempt_id: str | None,
        execution_status: ExecutionStatus | None,
        evaluation_status: EvaluationStatus | None,
        progress: dict[str, Any] | None,
        metrics: dict[str, Any] | None,
        error_message: str | None,
        questions: Sequence[QuizQuestionRecord],
        results: Sequence[QuizQuestionResultIn],
        events: Sequence[QuizEventIn],
        raw_score: float | None,
        max_score: float | None,
    ) -> tuple[QuizRunRecord, int, int, int]: ...

    async def apply_grades(
        self,
        run_id: UUID,
        *,
        user_id: UUID,
        updates: Sequence[dict[str, Any]],
        source: GradingSource,
        evaluation_status: EvaluationStatus,
        metrics: dict[str, Any],
    ) -> QuizRunRecord: ...


class Repositories(Protocol):
    """Bundle handed to services for one request."""

    users: UserRepository
    workers: WorkerRepository
    worker_tokens: WorkerTokenRepository
    sessions: SessionRepository
    jobs: JobRepository
    job_events: JobEventRepository
    artifacts: ArtifactRepository
    quizzes: QuizRepository
    health: HealthRepository


class RepositoryFactory(Protocol):
    """FastAPI dependency: ``async with factory() as repos: ...``."""

    def __call__(self) -> AbstractAsyncContextManager[Repositories]: ...


__all__ = [
    "ArtifactRepository",
    "ConnectionProvider",
    "HealthRepository",
    "JobEventRepository",
    "JobRepository",
    "QuizRepository",
    "Repositories",
    "RepositoryFactory",
    "SessionRepository",
    "UserRepository",
    "WorkerRepository",
    "WorkerTokenRepository",
]
