"""Job contracts: handler registry, admin requests/views and worker lease operations."""

import hashlib
import json
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from ponki_contracts.common import (
    IdempotencyKey,
    RequestModel,
    ResponseModel,
    Slug,
    UtcDateTime,
)
from ponki_contracts.lifecycle import JobEventType, JobStatus
from ponki_contracts.quizzes import (
    QuizJobPayload,
    QuizJobResult,
    QuizSyncGradesPayload,
)

# ---------------------------------------------------------------- handler registry


class Capability(StrEnum):
    """Capabilities a worker may be granted. Server-side allowlist; extended per phase."""

    ECHO = "echo"
    AGENT_CODEX = "agent_codex"
    AGENT_ANTIGRAVITY = "agent_antigravity"
    AGENT_OPENCODE = "agent_opencode"
    QUIZ_MOODLE = "quiz_moodle"


class JobType(StrEnum):
    ECHO = "echo"
    AGENT_CODEX = "agent_codex"
    AGENT_ANTIGRAVITY = "agent_antigravity"
    AGENT_OPENCODE = "agent_opencode"
    QUIZ_MOODLE = "quiz.moodle"
    QUIZ_SYNC_GRADES = "quiz.moodle.sync_grades"


class EchoPayload(RequestModel):
    message: str = Field(min_length=1, max_length=4096)


class EchoResult(RequestModel):
    message: str = Field(min_length=1, max_length=4096)


MAX_ARTIFACTS = 50
MAX_ARTIFACTS_BYTES = 100 * 1024 * 1024
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AgentMode(StrEnum):
    READ_ONLY = "read_only"
    WORKSPACE_WRITE = "workspace_write"


class AgentRunPayload(RequestModel):
    """Agent job input. Deliberately has no command, path, environment, flag or model field:
    the local adapter decides how the agent runs (ADR-0009/0010). ``prompt`` is untrusted."""

    prompt: str = Field(min_length=1, max_length=32_000)
    mode: AgentMode = AgentMode.READ_ONLY
    timeout_seconds: int = Field(default=900, ge=60, le=3600)
    requires_approval: bool = True


class AgentUsage(RequestModel):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ArtifactInfo(RequestModel):
    """Metadata only: the file stays on the worker's PC."""

    name: str = Field(min_length=1, max_length=200, description="Relative POSIX path.")
    media_type: str = Field(min_length=3, max_length=100, pattern=r"^[\w.+-]+/[\w.+-]+$")
    size_bytes: int = Field(ge=0, le=MAX_ARTIFACTS_BYTES)
    sha256: Sha256Hex

    @field_validator("name")
    @classmethod
    def _relative(cls, value: str) -> str:
        parts = value.split("/")
        if "\\" in value or any(p in ("", ".", "..") for p in parts) or not value.isprintable():
            raise ValueError("artifact name must be a clean relative path")
        return value


class AgentRunResult(RequestModel):
    summary: str = Field(min_length=1, max_length=16_000)
    duration_ms: int = Field(ge=0)
    usage: AgentUsage | None = None
    artifacts: list[ArtifactInfo] = Field(default_factory=list, max_length=MAX_ARTIFACTS)

    @model_validator(mode="after")
    def _limits(self) -> Self:
        if len({a.name for a in self.artifacts}) != len(self.artifacts):
            raise ValueError("artifact names must be unique")
        if sum(a.size_bytes for a in self.artifacts) > MAX_ARTIFACTS_BYTES:
            raise ValueError("artifacts exceed the total size limit")
        return self


class JobHandlerSpec(BaseModel):
    """What a job type needs and how its JSON payload/result are validated."""

    model_config = {"frozen": True, "arbitrary_types_allowed": True}

    payload_model: type[RequestModel]
    result_model: type[RequestModel]
    required_capabilities: frozenset[Capability]
    # Phase 1 only runs side-effect-free handlers. Irreversible handlers (later phases) must
    # set this False so the server never auto-retries them without reconciliation.
    retryable: bool = True


JOB_HANDLERS: dict[JobType, JobHandlerSpec] = {
    JobType.ECHO: JobHandlerSpec(
        payload_model=EchoPayload,
        result_model=EchoResult,
        required_capabilities=frozenset({Capability.ECHO}),
    ),
    # Never auto-retried: repeating a run spends the owner's subscription again.
    JobType.AGENT_CODEX: JobHandlerSpec(
        payload_model=AgentRunPayload,
        result_model=AgentRunResult,
        required_capabilities=frozenset({Capability.AGENT_CODEX}),
        retryable=False,
    ),
    JobType.AGENT_ANTIGRAVITY: JobHandlerSpec(
        payload_model=AgentRunPayload,
        result_model=AgentRunResult,
        required_capabilities=frozenset({Capability.AGENT_ANTIGRAVITY}),
        retryable=False,
    ),
    JobType.AGENT_OPENCODE: JobHandlerSpec(
        payload_model=AgentRunPayload,
        result_model=AgentRunResult,
        required_capabilities=frozenset({Capability.AGENT_OPENCODE}),
        retryable=False,
    ),
    # Quiz runs execute real Moodle lab attempts and model inference: never auto-retried.
    JobType.QUIZ_MOODLE: JobHandlerSpec(
        payload_model=QuizJobPayload,
        result_model=QuizJobResult,
        required_capabilities=frozenset({Capability.QUIZ_MOODLE}),
        retryable=False,
    ),
    JobType.QUIZ_SYNC_GRADES: JobHandlerSpec(
        payload_model=QuizSyncGradesPayload,
        result_model=QuizJobResult,
        required_capabilities=frozenset({Capability.QUIZ_MOODLE}),
        retryable=True,
    ),
}


def validate_payload(job_type: JobType, payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalise a payload for ``job_type``. Raises ``ValidationError``."""
    model = JOB_HANDLERS[job_type].payload_model.model_validate(payload)
    return model.model_dump(mode="json")


def validate_result(job_type: JobType, result: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalise a result for ``job_type``. Raises ``ValidationError``."""
    model = JOB_HANDLERS[job_type].result_model.model_validate(result)
    return model.model_dump(mode="json")


def requires_approval(payload: dict[str, Any]) -> bool:
    """Whether a validated payload sends the result to WAITING_APPROVAL (echo never does)."""
    return payload.get("requires_approval") is True


def result_digest(result: dict[str, Any]) -> str:
    """Canonical hash of a stored result, including its artifacts' hashes.

    An approval is bound to this value, so it can only cover the exact version reviewed.
    """
    canonical = json.dumps(
        result, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- limits

MIN_PRIORITY = 0
MAX_PRIORITY = 100
DEFAULT_PRIORITY = 50  # higher runs first
DEFAULT_MAX_ATTEMPTS = 3
MAX_MAX_ATTEMPTS = 10
MAX_LIST_LIMIT = 100
DEFAULT_LIST_LIMIT = 50


# ---------------------------------------------------------------- admin: create / read


class JobCreateRequest(RequestModel):
    """``POST /api/v1/jobs`` (admin).

    Idempotency: if ``idempotency_key`` repeats for the same user with an identical request
    the original job is returned with HTTP 200; with a different request -> 409
    ``IDEMPOTENCY_CONFLICT``. A new job returns 201.
    """

    type: JobType
    payload: dict[str, Any]
    priority: int = Field(default=DEFAULT_PRIORITY, ge=MIN_PRIORITY, le=MAX_PRIORITY)
    max_attempts: int = Field(default=DEFAULT_MAX_ATTEMPTS, ge=1, le=MAX_MAX_ATTEMPTS)
    scheduled_at: UtcDateTime | None = Field(
        default=None, description="Not claimable before this instant. Defaults to now()."
    )
    deadline_at: UtcDateTime | None = Field(
        default=None, description="After this instant the job fails with deadline_exceeded."
    )
    idempotency_key: IdempotencyKey | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        try:
            normalised = validate_payload(self.type, self.payload)
        except ValidationError as exc:
            raise ValueError(f"invalid payload for job type {self.type.value}: {exc}") from exc
        object.__setattr__(self, "payload", normalised)
        if (
            self.deadline_at is not None
            and self.scheduled_at is not None
            and self.deadline_at <= self.scheduled_at
        ):
            raise ValueError("deadline_at must be later than scheduled_at")
        return self


class JobErrorInfo(RequestModel):
    """Sanitised failure description. Never contains secrets, tokens or stack traces.

    Strict because workers send it; the API also returns it inside ``JobView``."""

    code: Slug
    message: str = Field(max_length=2000)
    retryable: bool


class JobView(ResponseModel):
    """Admin view of a job. Never exposes ``lease_token``."""

    id: UUID
    type: JobType
    status: JobStatus
    priority: int
    payload: dict[str, Any]
    result: dict[str, Any] | None
    result_sha256: str | None = Field(
        default=None, description="result_digest(result). Send it back to approve or reject."
    )
    error: JobErrorInfo | None
    required_capabilities: list[Capability]
    assigned_worker_id: UUID | None
    attempts: int
    max_attempts: int
    idempotency_key: str | None
    scheduled_at: UtcDateTime
    deadline_at: UtcDateTime | None
    lease_expires_at: UtcDateTime | None
    created_at: UtcDateTime
    updated_at: UtcDateTime
    completed_at: UtcDateTime | None


class JobListResponse(ResponseModel):
    """``GET /api/v1/jobs?status=&limit=&cursor=`` (admin). Ordered by created_at DESC, id."""

    items: list[JobView]
    next_cursor: str | None = Field(default=None, description="Opaque; pass back as `cursor`.")


class JobEventView(ResponseModel):
    id: UUID
    job_id: UUID
    worker_id: UUID | None
    event_type: JobEventType
    metadata: dict[str, Any]
    created_at: UtcDateTime


class JobCancelRequest(RequestModel):
    """``POST /api/v1/jobs/{id}/cancel`` (admin). Body optional."""

    reason: str | None = Field(default=None, max_length=500)


class JobDecisionRequest(RequestModel):
    """``POST /api/v1/jobs/{id}/approve`` and ``/reject`` (admin).

    409 ``CONFLICT`` if ``subject_sha256`` is not the stored result's digest. Repeating the same
    decision on the same version is idempotent. Approving never triggers an external action.
    """

    subject_sha256: Sha256Hex
    note: str | None = Field(default=None, max_length=500)


class ArtifactView(ResponseModel):
    id: UUID
    job_id: UUID
    name: str
    media_type: str
    size_bytes: int
    sha256: str
    created_at: UtcDateTime


class ArtifactListResponse(ResponseModel):
    items: list[ArtifactView]


# ---------------------------------------------------------------- worker: lease operations


class JobClaimRequest(RequestModel):
    """``POST /api/v1/jobs/claim`` (worker).

    Worker identity and capabilities come from the token. ``job_types`` can only *narrow*
    the set of claimable types; it never widens the worker's granted capabilities.
    """

    job_types: list[JobType] | None = Field(default=None, min_length=1)


class Lease(ResponseModel):
    token: UUID = Field(description="Secret to the holding worker. Send back on every call.")
    expires_at: UtcDateTime
    heartbeat_interval_seconds: int = Field(gt=0)


class ClaimedJob(ResponseModel):
    id: UUID
    type: JobType
    payload: dict[str, Any]
    attempt: int = Field(ge=1, description="1-based attempt number of this execution.")
    max_attempts: int
    deadline_at: UtcDateTime | None
    lease: Lease


class JobClaimResponse(ResponseModel):
    """Always HTTP 200. ``job`` is null when nothing is claimable."""

    job: ClaimedJob | None
    retry_after_seconds: int = Field(
        ge=0, description="Server polling hint for the next claim when job is null."
    )
    server_time: UtcDateTime


class LeaseBoundRequest(RequestModel):
    lease_token: UUID


class JobHeartbeatRequest(LeaseBoundRequest):
    """``POST /api/v1/jobs/{id}/heartbeat`` (lease holder). Renews only this job's lease."""


class JobHeartbeatResponse(ResponseModel):
    lease_expires_at: UtcDateTime
    server_time: UtcDateTime


class JobCompleteRequest(LeaseBoundRequest):
    """``POST /api/v1/jobs/{id}/complete``. ``result`` is validated against the job type."""

    result: dict[str, Any]


class JobFailRequest(LeaseBoundRequest):
    """``POST /api/v1/jobs/{id}/fail``. The server may still refuse to retry (policy/attempts)."""

    error: JobErrorInfo


class JobAck(ResponseModel):
    """Response to complete/fail. Replaying the same call with the same lease returns
    the same ack (HTTP 200) instead of an error, without overwriting the stored outcome."""

    id: UUID
    status: JobStatus
    attempts: int
    next_attempt_at: UtcDateTime | None = Field(
        default=None, description="Set when the failure was re-queued for retry."
    )
