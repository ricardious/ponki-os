"""Internal persistence records returned by repositories.

These are *not* wire contracts: they may carry internal fields (``lease_token``,
``token_hash``) that must never be serialised to clients. Services map them to the
``ponki_contracts`` views.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from ponki_contracts.jobs import Capability, JobType
from ponki_contracts.lifecycle import JobEventType, JobStatus


@dataclass(frozen=True, slots=True)
class UserRecord:
    id: UUID
    name: str
    email: str
    role: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class WorkerRecord:
    id: UUID
    user_id: UUID
    name: str
    capabilities: frozenset[Capability]
    enabled: bool
    last_heartbeat: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class WorkerIdentity:
    """Result of authenticating a worker token. Only produced for active tokens of
    enabled workers (not revoked, not expired — evaluated with the DB clock)."""

    worker_id: UUID
    user_id: UUID
    token_id: UUID
    capabilities: frozenset[Capability]


@dataclass(frozen=True, slots=True)
class NewJob:
    user_id: UUID
    type: JobType
    payload: dict[str, Any]
    required_capabilities: frozenset[Capability]
    priority: int
    max_attempts: int
    scheduled_at: datetime | None  # None -> DB now()
    deadline_at: datetime | None
    idempotency_key: str | None


@dataclass(frozen=True, slots=True)
class JobRecord:
    id: UUID
    user_id: UUID
    type: JobType
    status: JobStatus
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: dict[str, Any] | None
    required_capabilities: frozenset[Capability]
    assigned_worker_id: UUID | None
    attempts: int
    max_attempts: int
    idempotency_key: str | None
    lease_token: UUID | None  # INTERNAL — never expose
    lease_expires_at: datetime | None
    scheduled_at: datetime
    deadline_at: datetime | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


@dataclass(frozen=True, slots=True)
class CreateJobOutcome:
    job: JobRecord
    created: bool  # False -> idempotent replay of an identical earlier request


@dataclass(frozen=True, slots=True)
class FinishOutcome:
    job: JobRecord
    replayed: bool  # True -> same lease already finished with the same outcome
    next_attempt_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class JobPage:
    items: list[JobRecord]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class JobEventRecord:
    id: UUID
    job_id: UUID
    worker_id: UUID | None
    event_type: JobEventType
    metadata: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ArtifactRecord:
    id: UUID
    job_id: UUID
    name: str
    media_type: str
    size_bytes: int
    sha256: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    requeued: int = 0
    failed: int = 0
    deadline_exceeded: int = 0
    job_ids: list[UUID] = field(default_factory=list)
