"""asyncpg implementation of the transactional job queue (ADR-0006, docs/DATABASE.md).

Atomicity strategy
------------------
* Hot paths (``create``, ``claim``, ``renew_lease``, ``complete``) are **one SQL statement**
  using data-modifying CTEs: the state change and its ``job_events`` row commit together, and
  over Hyperdrive each call costs one round-trip instead of BEGIN/…/COMMIT.
* Paths that must decide in Python using the contract's executable spec
  (:func:`ponki_contracts.lifecycle.resolve_failure`) — ``fail``, ``cancel``,
  ``recover_expired`` — lock the rows first (``FOR UPDATE`` / ``FOR UPDATE SKIP LOCKED``) inside
  an explicit transaction on the same connection.
* Every lease-bound mutation is a conditional ``UPDATE`` on ``status = 'RUNNING' AND
  assigned_worker_id AND lease_token AND lease_expires_at > now()``; zero affected rows means
  the lease is not valid and the reason is then diagnosed (read-only) for the error contract.

Delivery guarantee: **at-least-once**. A lease guarantees that no two workers hold a *valid*
lease on the same job at the same instant, not that a job body runs only once.

Lease fingerprints
------------------
Every event that starts or ends a lease stores ``lease_token_sha256`` (``lease_token_fingerprint``)
and ``source`` in ``metadata``. After the job leaves RUNNING the plaintext token is gone, and
these fingerprints let a repeated ``complete``/``fail`` be recognised as a replay and let a
rejected call carry a precise :class:`LeaseLostReason`.
"""

import base64
import binascii
import hashlib
import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import (
    ApprovalMismatchError,
    IdempotencyConflictError,
    InvalidJobTransitionError,
    LeaseLostError,
    NotFoundError,
    RepositoryError,
)
from ponki_api.repositories.postgres._common import (
    JOB_COLUMNS,
    as_uuid,
    db_errors,
    dump_capabilities,
    dump_json,
    job_from_row,
    load_json,
    opt_uuid,
)
from ponki_api.repositories.records import (
    CreateJobOutcome,
    FinishOutcome,
    JobPage,
    JobRecord,
    NewJob,
    RecoveryReport,
    WorkerIdentity,
)
from ponki_api.security.tokens import lease_token_fingerprint
from ponki_contracts.errors import ErrorCode, LeaseLostReason
from ponki_contracts.jobs import JOB_HANDLERS, MAX_LIST_LIMIT, JobType, result_digest
from ponki_contracts.lifecycle import (
    TERMINAL_STATUSES,
    TRIGGER_EVENT,
    JobEventType,
    JobStatus,
    JobTrigger,
    LeasePolicy,
    RetryPolicy,
    next_status,
    resolve_failure,
)


class InvalidCursorError(RepositoryError):
    """The opaque list cursor could not be decoded (client tampering or a stale format)."""

    code = ErrorCode.VALIDATION_ERROR


# Event ``source`` values (metadata) — who caused the transition.
SOURCE_WORKER = "worker"
SOURCE_ADMIN = "admin"
SOURCE_RECOVERY = "recovery"

# S608 (noqa below): the f-strings only interpolate constant column lists / predicates defined
# in this module. Every value is a bound parameter ($n); nothing user-supplied reaches SQL text.

_LEASE_PREDICATE = """
    id = $1 AND status = 'RUNNING' AND assigned_worker_id = $2 AND lease_token = $3
    AND lease_expires_at > now()
"""

# ------------------------------------------------------------------------------- create

_CREATE = f"""
WITH ins AS (
    INSERT INTO jobs (user_id, type, priority, payload, required_capabilities, max_attempts,
                      idempotency_key, scheduled_at, deadline_at)
    VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6, $7, coalesce($8::timestamptz, now()), $9)
    ON CONFLICT ON CONSTRAINT jobs_user_idempotency_key DO NOTHING
    RETURNING {JOB_COLUMNS}
), ev AS (
    INSERT INTO job_events (job_id, event_type, metadata)
    SELECT id, 'created', $10::jsonb FROM ins
)
SELECT * FROM ins
"""  # noqa: S608

_FIND_IDEMPOTENT = f"""
SELECT {JOB_COLUMNS},
       (SELECT e.metadata ->> 'request_sha256' FROM job_events e
        WHERE e.job_id = jobs.id AND e.event_type = 'created'
        ORDER BY e.created_at LIMIT 1) AS request_sha256
FROM jobs WHERE user_id = $1 AND idempotency_key = $2
"""  # noqa: S608

# -------------------------------------------------------------------------------- claim

_CLAIM = f"""
WITH candidate AS (
    SELECT id FROM jobs
    WHERE user_id = $1
      AND status = 'QUEUED'
      AND scheduled_at <= now()
      AND (deadline_at IS NULL OR deadline_at > now())
      AND attempts < max_attempts
      AND required_capabilities <@ $2::jsonb
      AND ($3::text[] IS NULL OR type = ANY ($3::text[]))
    ORDER BY priority DESC, scheduled_at, created_at, id
    LIMIT 1
    FOR UPDATE SKIP LOCKED
), claimed AS (
    UPDATE jobs AS j
    SET status = 'RUNNING', attempts = j.attempts + 1, assigned_worker_id = $4,
        lease_token = $5, lease_expires_at = now() + $6::interval, updated_at = now()
    FROM candidate
    WHERE j.id = candidate.id AND j.status = 'QUEUED'
    RETURNING {", ".join(f"j.{c.strip()}" for c in JOB_COLUMNS.split(","))}
), ev AS (
    INSERT INTO job_events (job_id, worker_id, event_type, metadata)
    SELECT id, $4, 'claimed',
           jsonb_build_object('attempt', attempts, 'lease_token_sha256', $7::text,
                              'source', 'worker')
    FROM claimed
)
SELECT * FROM claimed
"""  # noqa: S608

# ---------------------------------------------------------------------- lease-bound ops

_RENEW = f"""
UPDATE jobs SET lease_expires_at = now() + $4::interval, updated_at = now()
WHERE {_LEASE_PREDICATE}
RETURNING lease_expires_at
"""  # noqa: S608

_COMPLETE = f"""
WITH done AS (
    UPDATE jobs
    -- The approval gate comes from the stored payload, never from the worker's call.
    SET status = CASE WHEN payload -> 'requires_approval' = 'true'::jsonb
                      THEN 'WAITING_APPROVAL' ELSE 'COMPLETED' END,
        completed_at = CASE WHEN payload -> 'requires_approval' = 'true'::jsonb
                            THEN NULL ELSE now() END,
        result = $4::jsonb, error = NULL, lease_token = NULL, lease_expires_at = NULL,
        updated_at = now()
    WHERE {_LEASE_PREDICATE}
    RETURNING {JOB_COLUMNS}
), ev AS (
    INSERT INTO job_events (job_id, worker_id, event_type, metadata)
    SELECT id, $2,
           CASE WHEN status = 'WAITING_APPROVAL' THEN 'approval_requested' ELSE 'completed' END,
           jsonb_build_object('attempt', attempts, 'lease_token_sha256', $5::text,
                              'source', 'worker')
    FROM done
), art AS (
    INSERT INTO artifacts (job_id, name, media_type, size_bytes, sha256)
    SELECT done.id, a.name, a.media_type, a.size_bytes, a.sha256
    FROM done, jsonb_to_recordset(coalesce($4::jsonb -> 'artifacts', '[]'::jsonb))
         AS a(name text, media_type text, size_bytes bigint, sha256 text)
)
SELECT * FROM done
"""  # noqa: S608

_LOCK_FOR_FAIL = f"""
SELECT type, attempts, max_attempts,
       (deadline_at IS NOT NULL AND deadline_at <= now()) AS deadline_passed
FROM jobs WHERE {_LEASE_PREDICATE}
FOR UPDATE
"""  # noqa: S608

_APPLY_FAIL = f"""
WITH u AS (
    UPDATE jobs
    SET status = $2,
        error = $3::jsonb,
        lease_token = NULL,
        lease_expires_at = NULL,
        scheduled_at = CASE WHEN $2 = 'QUEUED' THEN now() + $4::interval ELSE scheduled_at END,
        completed_at = CASE WHEN $2 = 'QUEUED' THEN NULL ELSE now() END,
        updated_at = now()
    WHERE id = $1 AND status = 'RUNNING'
    RETURNING {JOB_COLUMNS}
), ev AS (
    INSERT INTO job_events (job_id, worker_id, event_type, metadata)
    SELECT id, $5, $6,
           $7::jsonb || CASE WHEN status = 'QUEUED'
                             THEN jsonb_build_object('next_attempt_at', scheduled_at)
                             ELSE '{{}}'::jsonb END
    FROM u
)
SELECT * FROM u
"""  # noqa: S608

_DIAGNOSE_JOB = f"""
SELECT {", ".join(f"j.{c.strip()}" for c in JOB_COLUMNS.split(","))},
       (j.lease_expires_at IS NOT NULL AND j.lease_expires_at <= now()) AS lease_is_expired,
       w.user_id AS worker_user_id
FROM jobs j LEFT JOIN workers w ON w.id = $2
WHERE j.id = $1
"""  # noqa: S608

_LEASE_EVENTS = """
SELECT event_type, worker_id, metadata FROM job_events
WHERE job_id = $1 AND metadata ->> 'lease_token_sha256' = $2
ORDER BY created_at, id
"""

# ------------------------------------------------------------------------------- cancel

_LOCK_FOR_CANCEL = """
SELECT status, attempts, assigned_worker_id, lease_token FROM jobs
WHERE id = $1 AND user_id = $2
FOR UPDATE
"""

_APPLY_CANCEL = f"""
WITH u AS (
    UPDATE jobs
    SET status = 'CANCELLED', lease_token = NULL, lease_expires_at = NULL,
        completed_at = now(), updated_at = now()
    WHERE id = $1 AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL')
    RETURNING {JOB_COLUMNS}
), ev AS (
    INSERT INTO job_events (job_id, worker_id, event_type, metadata)
    SELECT id, $2, 'cancelled', $3::jsonb FROM u
)
SELECT * FROM u
"""  # noqa: S608

# ----------------------------------------------------------------------------- approval

_LOCK_FOR_DECISION = f"""
SELECT {JOB_COLUMNS} FROM jobs WHERE id = $1 AND user_id = $2 FOR UPDATE
"""  # noqa: S608

_APPLY_DECISION = f"""
WITH u AS (
    UPDATE jobs SET status = $2, completed_at = now(), updated_at = now()
    WHERE id = $1 AND status = 'WAITING_APPROVAL'
    RETURNING {JOB_COLUMNS}
), ap AS (
    INSERT INTO approvals (job_id, subject_sha256, decision, decided_by, note)
    SELECT id, $3, $4, user_id, $5 FROM u
), ev AS (
    INSERT INTO job_events (job_id, event_type, metadata)
    SELECT id, $4, jsonb_build_object('source', 'admin', 'subject_sha256', $3::text) FROM u
)
SELECT * FROM u
"""  # noqa: S608

# ----------------------------------------------------------------------------- recovery

_LOCK_EXPIRED = """
SELECT id, type, status, attempts, max_attempts, assigned_worker_id, lease_token,
       (deadline_at IS NOT NULL AND deadline_at <= now()) AS deadline_passed
FROM jobs
WHERE (status = 'RUNNING' AND lease_expires_at <= now())
   OR (status IN ('QUEUED', 'RUNNING') AND deadline_at <= now())
ORDER BY coalesce(lease_expires_at, deadline_at), id
LIMIT $1
FOR UPDATE SKIP LOCKED
"""

_APPLY_RECOVERY = """
WITH x AS (
    SELECT * FROM unnest($1::uuid[], $2::text[], $3::interval[], $4::text[], $5::text[],
                         $6::uuid[], $7::text[])
        AS x(id, new_status, delay, error, event_type, event_worker, metadata)
), u AS (
    UPDATE jobs AS j
    SET status = x.new_status,
        error = x.error::jsonb,
        lease_token = NULL,
        lease_expires_at = NULL,
        scheduled_at = CASE WHEN x.new_status = 'QUEUED' THEN now() + x.delay
                            ELSE j.scheduled_at END,
        completed_at = CASE WHEN x.new_status = 'QUEUED' THEN NULL ELSE now() END,
        updated_at = now()
    FROM x
    WHERE j.id = x.id AND j.status IN ('QUEUED', 'RUNNING')
    RETURNING j.id, j.status, j.scheduled_at
)
INSERT INTO job_events (job_id, worker_id, event_type, metadata)
SELECT u.id, x.event_worker, x.event_type,
       x.metadata::jsonb || CASE WHEN u.status = 'QUEUED'
                                 THEN jsonb_build_object('next_attempt_at', u.scheduled_at)
                                 ELSE '{}'::jsonb END
FROM u JOIN x ON x.id = u.id
"""

# -------------------------------------------------------------------------------- reads

_SELECT_JOB = f"SELECT {JOB_COLUMNS} FROM jobs WHERE id = $1 AND user_id = $2"  # noqa: S608

_LIST_BASE = f"SELECT {JOB_COLUMNS} FROM jobs WHERE user_id = $1"  # noqa: S608
_LIST_ORDER = " ORDER BY created_at DESC, id DESC LIMIT $2"
_LIST_QUERIES: dict[tuple[bool, bool], str] = {
    # (has_status, has_cursor) -> fixed SQL text; values are always bound parameters.
    (False, False): _LIST_BASE + _LIST_ORDER,
    (True, False): _LIST_BASE + " AND status = $3" + _LIST_ORDER,
    (False, True): _LIST_BASE + " AND (created_at, id) < ($3, $4)" + _LIST_ORDER,
    (True, True): _LIST_BASE + " AND status = $5 AND (created_at, id) < ($3, $4)" + _LIST_ORDER,
}


# ------------------------------------------------------------------------------ helpers


def request_fingerprint(job: NewJob) -> str:
    """Canonical hash of the fields that define "the same request" for idempotency.

    Stored in the ``created`` event; compared on replay. Hashing the *request* (not the row)
    keeps replays correct even after retries moved ``scheduled_at`` forward.
    """

    def ts(value: datetime | None) -> str | None:
        return None if value is None else value.astimezone(UTC).isoformat()

    canonical = json.dumps(
        {
            "type": JobType(job.type).value,
            "payload": job.payload,
            "priority": job.priority,
            "max_attempts": job.max_attempts,
            "scheduled_at": ts(job.scheduled_at),
            "deadline_at": ts(job.deadline_at),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def encode_cursor(created_at: datetime, job_id: UUID) -> str:
    raw = json.dumps([created_at.astimezone(UTC).isoformat(), str(job_id)]).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        ts_text, id_text = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        created_at = datetime.fromisoformat(ts_text)
        if created_at.tzinfo is None:
            raise ValueError("naive cursor timestamp")
        return created_at, UUID(id_text)
    except (ValueError, TypeError, binascii.Error, UnicodeError) as exc:
        raise InvalidCursorError("invalid cursor") from exc


def _error_info(code: str, message: str, *, retryable: bool) -> dict[str, Any]:
    """Same shape as ``ponki_contracts.jobs.JobErrorInfo``."""
    return {"code": code, "message": message, "retryable": retryable}


def _meta(row: Mapping[str, Any]) -> dict[str, Any]:
    value = row["metadata"]
    return load_json(value) if isinstance(value, str) else dict(value)


class PostgresJobRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    # ------------------------------------------------------------------ create / read

    async def create(self, job: NewJob) -> CreateJobOutcome:
        fingerprint = request_fingerprint(job)
        created_meta = {
            "source": SOURCE_ADMIN,
            "priority": job.priority,
            "max_attempts": job.max_attempts,
            "request_sha256": fingerprint,
        }
        async with db_errors():
            row = await self._conn.fetchrow(
                _CREATE,
                job.user_id,
                JobType(job.type).value,
                job.priority,
                dump_json(job.payload),
                dump_capabilities(job.required_capabilities),
                job.max_attempts,
                job.idempotency_key,
                job.scheduled_at,
                job.deadline_at,
                dump_json(created_meta),
            )
            if row is not None:
                return CreateJobOutcome(job=job_from_row(row), created=True)
            # ON CONFLICT DO NOTHING: an earlier (or concurrent, now committed) request with the
            # same (user_id, idempotency_key) exists. READ COMMITTED: this new statement sees it.
            existing = await self._conn.fetchrow(_FIND_IDEMPOTENT, job.user_id, job.idempotency_key)
        if existing is None:  # pragma: no cover - only if the key's row vanished (no deletes)
            raise RepositoryError("idempotent job disappeared")
        record = job_from_row(existing)
        if existing["request_sha256"] != fingerprint:
            raise IdempotencyConflictError(record.id)
        return CreateJobOutcome(job=record, created=False)

    async def get(self, job_id: UUID, *, user_id: UUID) -> JobRecord | None:
        async with db_errors():
            row = await self._conn.fetchrow(_SELECT_JOB, job_id, user_id)
        return None if row is None else job_from_row(row)

    async def list(
        self,
        *,
        user_id: UUID,
        status: JobStatus | None,
        limit: int,
        cursor: str | None,
    ) -> JobPage:
        if not 1 <= limit <= MAX_LIST_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_LIST_LIMIT}")
        args: list[Any] = [user_id, limit + 1]
        if cursor is not None:
            args.extend(decode_cursor(cursor))
        if status is not None:
            args.append(JobStatus(status).value)
        sql = _LIST_QUERIES[(status is not None, cursor is not None)]
        async with db_errors():
            rows = await self._conn.fetch(sql, *args)
        items = [job_from_row(r) for r in rows[:limit]]
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = encode_cursor(last.created_at, last.id)
        return JobPage(items=items, next_cursor=next_cursor)

    async def count_by_status(self, *, user_id: UUID) -> dict[JobStatus, int]:
        async with db_errors():
            rows = await self._conn.fetch(
                "SELECT status, count(*) AS n FROM jobs WHERE user_id = $1 GROUP BY status",
                user_id,
            )
        counts = dict.fromkeys(JobStatus, 0)
        for r in rows:
            counts[JobStatus(r["status"])] = int(r["n"])
        return counts

    # ------------------------------------------------------------------ claim / lease

    async def claim(
        self,
        *,
        worker: WorkerIdentity,
        job_types: frozenset[JobType] | None,
        lease: LeasePolicy,
    ) -> JobRecord | None:
        # Lease token from the OS CSPRNG (uuid4 -> os.urandom; crypto.getRandomValues in Pyodide).
        token = uuid.uuid4()
        types = None if job_types is None else sorted(JobType(t).value for t in job_types)
        async with db_errors():
            row = await self._conn.fetchrow(
                _CLAIM,
                worker.user_id,
                dump_capabilities(worker.capabilities),
                types,
                worker.worker_id,
                token,
                lease.duration,
                lease_token_fingerprint(token),
            )
        return None if row is None else job_from_row(row)

    async def renew_lease(
        self, job_id: UUID, *, worker_id: UUID, lease_token: UUID, lease: LeasePolicy
    ) -> datetime:
        async with db_errors():
            expires = await self._conn.fetchval(
                _RENEW, job_id, worker_id, lease_token, lease.duration
            )
            if expires is not None:
                return expires
            await self._lease_failure(job_id, worker_id, lease_token, replay_types=frozenset())
        raise AssertionError("unreachable")  # pragma: no cover

    async def complete(
        self,
        job_id: UUID,
        *,
        worker_id: UUID,
        lease_token: UUID,
        result: dict[str, Any],
    ) -> FinishOutcome:
        fp = lease_token_fingerprint(lease_token)
        async with db_errors():
            row = await self._conn.fetchrow(
                _COMPLETE, job_id, worker_id, lease_token, dump_json(result), fp
            )
            if row is not None:
                return FinishOutcome(job=job_from_row(row), replayed=False)
            return await self._lease_failure(
                job_id,
                worker_id,
                lease_token,
                replay_types=frozenset({JobEventType.COMPLETED, JobEventType.APPROVAL_REQUESTED}),
            )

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
        fp = lease_token_fingerprint(lease_token)
        async with db_errors():
            async with self._conn.transaction():
                locked = await self._conn.fetchrow(_LOCK_FOR_FAIL, job_id, worker_id, lease_token)
                if locked is not None:
                    # A non-retryable handler (irreversible side effects) is never auto-retried.
                    handler_retryable = JOB_HANDLERS[JobType(locked["type"])].retryable
                    trigger = resolve_failure(
                        attempts=locked["attempts"],
                        max_attempts=locked["max_attempts"],
                        retryable=retryable and handler_retryable,
                        deadline_passed=locked["deadline_passed"],
                    )
                    new_status = next_status(JobStatus.RUNNING, trigger)
                    delay = (
                        retry.delay_for(locked["attempts"])
                        if new_status is JobStatus.QUEUED
                        else None
                    )
                    meta = {
                        "attempt": locked["attempts"],
                        "lease_token_sha256": fp,
                        "source": SOURCE_WORKER,
                        "trigger": trigger.value,
                        "error_code": error.get("code"),
                    }
                    row = await self._conn.fetchrow(
                        _APPLY_FAIL,
                        job_id,
                        new_status.value,
                        dump_json(error),
                        delay,
                        worker_id,
                        TRIGGER_EVENT[trigger].value,
                        dump_json(meta),
                    )
                    if row is None:  # pragma: no cover - row is locked and RUNNING
                        raise RepositoryError("locked job changed state")
                    record = job_from_row(row)
                    return FinishOutcome(
                        job=record,
                        replayed=False,
                        next_attempt_at=record.scheduled_at
                        if record.status is JobStatus.QUEUED
                        else None,
                    )
            return await self._lease_failure(
                job_id,
                worker_id,
                lease_token,
                replay_types=frozenset(
                    {
                        JobEventType.FAILED,
                        JobEventType.RETRY_SCHEDULED,
                        JobEventType.DEADLINE_EXCEEDED,
                    }
                ),
            )

    async def _lease_failure(
        self,
        job_id: UUID,
        worker_id: UUID,
        lease_token: UUID,
        *,
        replay_types: frozenset[JobEventType],
    ) -> FinishOutcome:
        """Explain why a lease-bound UPDATE matched no row.

        Returns a ``replayed`` outcome when this exact lease already finished the job with the
        requested kind of outcome; otherwise raises :class:`NotFoundError` or
        :class:`LeaseLostError`. Read-only: it never changes state.
        """
        job = await self._conn.fetchrow(_DIAGNOSE_JOB, job_id, worker_id)
        if job is None or job["worker_user_id"] is None or job["worker_user_id"] != job["user_id"]:
            raise NotFoundError("job not found")
        record = job_from_row(job)

        fp = lease_token_fingerprint(lease_token)
        events = await self._conn.fetch(_LEASE_EVENTS, job_id, fp)
        claims = [e for e in events if e["event_type"] == JobEventType.CLAIMED]
        # The token was never issued for this job, or it was issued to another worker.
        if not claims or opt_uuid(claims[0]["worker_id"]) != worker_id:
            raise LeaseLostError(job_id, LeaseLostReason.NOT_OWNER)

        claim_meta = _meta(claims[0])
        ends = [e for e in events if e["event_type"] != JobEventType.CLAIMED]
        if not ends:
            # Lease never formally ended: it is still on the row but expired, or another
            # claim superseded it (cannot happen without an end event; kept defensive).
            if record.lease_token == lease_token and job["lease_is_expired"]:
                raise LeaseLostError(job_id, LeaseLostReason.EXPIRED)
            raise LeaseLostError(job_id, LeaseLostReason.SUPERSEDED)

        end = ends[-1]
        end_type = JobEventType(end["event_type"])
        end_meta = _meta(end)
        source = end_meta.get("source")

        if source == SOURCE_WORKER and end_type in replay_types:
            next_at = end_meta.get("next_attempt_at")
            return FinishOutcome(
                job=record,
                replayed=True,
                next_attempt_at=None if next_at is None else datetime.fromisoformat(next_at),
            )
        if source == SOURCE_WORKER:
            raise LeaseLostError(job_id, LeaseLostReason.FINISHED)
        if end_type is JobEventType.CANCELLED:
            raise LeaseLostError(job_id, LeaseLostReason.CANCELLED)
        if record.attempts > int(claim_meta.get("attempt", record.attempts)):
            raise LeaseLostError(job_id, LeaseLostReason.SUPERSEDED)
        raise LeaseLostError(job_id, LeaseLostReason.EXPIRED)

    # ------------------------------------------------------------------ cancel

    async def cancel(self, job_id: UUID, *, user_id: UUID, reason: str | None) -> JobRecord:
        async with db_errors(), self._conn.transaction():
            locked = await self._conn.fetchrow(_LOCK_FOR_CANCEL, job_id, user_id)
            if locked is None:
                raise NotFoundError("job not found")
            current = JobStatus(locked["status"])
            if current in TERMINAL_STATUSES:
                raise InvalidJobTransitionError(job_id, current, JobTrigger.CANCEL)
            next_status(current, JobTrigger.CANCEL)  # executable spec: raises if not allowed
            meta: dict[str, Any] = {
                "source": SOURCE_ADMIN,
                "previous_status": current.value,
                "reason": reason,
            }
            event_worker = None
            if current is JobStatus.RUNNING:
                meta["attempt"] = locked["attempts"]
                meta["lease_token_sha256"] = lease_token_fingerprint(as_uuid(locked["lease_token"]))
                event_worker = locked["assigned_worker_id"]
            row = await self._conn.fetchrow(_APPLY_CANCEL, job_id, event_worker, dump_json(meta))
            if row is None:  # pragma: no cover - row is locked and non-terminal
                raise RepositoryError("locked job changed state")
            return job_from_row(row)

    # ------------------------------------------------------------------ approval

    async def decide(
        self,
        job_id: UUID,
        *,
        user_id: UUID,
        approved: bool,
        subject_sha256: str,
        note: str | None,
    ) -> JobRecord:
        trigger = JobTrigger.APPROVE if approved else JobTrigger.REJECT
        decision = TRIGGER_EVENT[trigger].value
        async with db_errors(), self._conn.transaction():
            locked = await self._conn.fetchrow(_LOCK_FOR_DECISION, job_id, user_id)
            if locked is None:
                raise NotFoundError("job not found")
            job = job_from_row(locked)
            if job.status is not JobStatus.WAITING_APPROVAL:
                previous = await self._conn.fetchrow(
                    "SELECT decision, subject_sha256 FROM approvals WHERE job_id = $1", job_id
                )
                if previous is not None and tuple(previous) == (decision, subject_sha256):
                    return job  # idempotent repeat
                raise InvalidJobTransitionError(job_id, job.status, trigger)
            if job.result is None or result_digest(job.result) != subject_sha256:
                raise ApprovalMismatchError("result version does not match")
            row = await self._conn.fetchrow(
                _APPLY_DECISION,
                job_id,
                next_status(job.status, trigger).value,
                subject_sha256,
                decision,
                note,
            )
            if row is None:  # pragma: no cover - row is locked and waiting
                raise RepositoryError("locked job changed state")
            return job_from_row(row)

    # ------------------------------------------------------------------ recovery

    async def recover_expired(self, *, retry: RetryPolicy, limit: int = 100) -> RecoveryReport:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        ids: list[UUID] = []
        statuses: list[str] = []
        delays: list[Any] = []
        errors: list[str] = []
        event_types: list[str] = []
        event_workers: list[UUID | None] = []
        metas: list[str] = []
        requeued = failed = deadline = 0

        async with db_errors(), self._conn.transaction():
            rows = await self._conn.fetch(_LOCK_EXPIRED, limit)
            for r in rows:
                status = JobStatus(r["status"])
                meta: dict[str, Any] = {"source": SOURCE_RECOVERY, "previous_status": status.value}
                if status is JobStatus.QUEUED:
                    trigger = JobTrigger.DEADLINE_EXCEEDED
                    worker = None
                else:
                    trigger = resolve_failure(
                        attempts=r["attempts"],
                        max_attempts=r["max_attempts"],
                        retryable=JOB_HANDLERS[JobType(r["type"])].retryable,
                        deadline_passed=r["deadline_passed"],
                        lease_expired=True,
                    )
                    worker = r["assigned_worker_id"]
                    meta["attempt"] = r["attempts"]
                    meta["lease_token_sha256"] = lease_token_fingerprint(as_uuid(r["lease_token"]))
                new_status = next_status(status, trigger)
                meta["trigger"] = trigger.value
                if trigger is JobTrigger.DEADLINE_EXCEEDED:
                    deadline += 1
                    err = _error_info(
                        "deadline_exceeded", "deadline passed before completion", retryable=False
                    )
                elif new_status is JobStatus.QUEUED:
                    requeued += 1
                    err = _error_info(
                        "lease_expired",
                        "lease expired before a result was reported",
                        retryable=True,
                    )
                else:
                    failed += 1
                    err = _error_info(
                        "lease_expired", "lease expired and no attempts remain", retryable=False
                    )
                ids.append(as_uuid(r["id"]))
                statuses.append(new_status.value)
                delays.append(
                    retry.delay_for(r["attempts"]) if new_status is JobStatus.QUEUED else None
                )
                errors.append(dump_json(err))
                event_types.append(TRIGGER_EVENT[trigger].value)
                event_workers.append(worker)
                metas.append(dump_json(meta))
            if ids:
                await self._conn.execute(
                    _APPLY_RECOVERY,
                    ids,
                    statuses,
                    delays,
                    errors,
                    event_types,
                    event_workers,
                    metas,
                )
        return RecoveryReport(
            requeued=requeued, failed=failed, deadline_exceeded=deadline, job_ids=ids
        )
