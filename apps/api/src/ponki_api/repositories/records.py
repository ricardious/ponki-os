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
from ponki_contracts.quizzes import (
    EvaluationStatus,
    ExecutionStatus,
    GradingSource,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuestionStatus,
    QuestionType,
    QuizEngine,
    QuizMode,
)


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
class SessionIdentity:
    """An active dashboard session (redeemed, not revoked, not expired by the DB clock)."""

    session_id: UUID
    user_id: UUID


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


@dataclass(frozen=True, slots=True)
class QuizTargetRecord:
    id: UUID
    user_id: UUID
    slug: str
    label: str
    base_url: str
    allowed_hosts: list[str]
    auth_mode: MoodleAuthMode
    enabled: bool
    notes: str | None
    created_at: datetime
    updated_at: datetime
    worker_id: UUID | None = None
    account_label: str | None = None
    is_default: bool = False
    connection_status: MoodleConnectionStatus = MoodleConnectionStatus.DISCONNECTED
    status_detail: str | None = None
    last_verified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class QuizRunRecord:
    id: UUID
    user_id: UUID
    job_id: UUID | None
    target_id: UUID
    target_slug: str
    quiz_id: str
    mode: QuizMode
    engine: QuizEngine
    provider: str
    model: str
    config: dict[str, Any]
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    progress: dict[str, Any]
    metrics: dict[str, Any]
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    graded_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class QuizAttemptRecord:
    id: UUID
    run_id: UUID
    attempt_number: int
    moodle_attempt_id: str | None
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    raw_score: float | None
    max_score: float | None
    started_at: datetime | None
    finished_at: datetime | None
    graded_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class QuizQuestionRow:
    id: UUID
    run_id: UUID
    attempt_id: UUID | None
    question_id: str
    question_key: str
    question_index: int
    question_type: QuestionType
    content: list[dict[str, Any]]
    options: list[dict[str, Any]]
    has_images: bool
    remaining_ms: int | None
    metadata: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class QuizResultRow:
    id: UUID
    run_id: UUID
    attempt_id: UUID | None
    question_id: str
    question_key: str
    question_index: int
    question_type: QuestionType
    is_visual: bool
    provider: str
    model: str
    raw_response: str | None
    selected: list[int]
    selected_option_keys: list[str]
    answer_text: str | None
    answer_fields: dict[str, str]
    extraction_ms: float
    download_ms: float
    processing_ms: float
    serialization_ms: float
    inference_ms: float
    submission_ms: float
    total_ms: float
    status: QuestionStatus
    error_code: str | None
    error_message: str | None
    input_tokens: int | None
    output_tokens: int | None
    image_tokens: int | None
    estimated_cost_usd: float | None
    cost_source: str | None
    mcp_calls: int
    image_count: int
    image_bytes: int
    cache_hits: int
    cache_misses: int
    correct: bool | None
    score: float | None
    max_score: float | None
    correct_answer: dict[str, Any] | None
    grading_source: GradingSource | None
    grading_note: str | None
    graded_at: datetime | None
    created_at: datetime
    updated_at: datetime
    prompt_build_ms: float = 0.0
    validation_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class QuizUserDefaultsRecord:
    user_id: UUID
    default_target: str | None
    mode: QuizMode
    engine: QuizEngine
    provider: str
    model: str
    config: dict[str, Any]
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class QuizEventRow:
    id: UUID
    run_id: UUID
    event_uid: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime
