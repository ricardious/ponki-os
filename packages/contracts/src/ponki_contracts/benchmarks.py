"""Moodle AI Benchmark Engine contracts (API <-> local worker <-> dashboard).

Pure Python + Pydantic only (Pyodide-safe). Separates execution lifecycle from
deferred evaluation so ungraded runs remain valid and pending answers are never
counted as incorrect.
"""

from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from ponki_contracts.common import (
    IdempotencyKey,
    RequestModel,
    ResponseModel,
    Slug,
    UtcDateTime,
)
from ponki_contracts.moodle_url import ParsedMoodleQuizUrl

# ---------------------------------------------------------------- enums


class ExecutionStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIALLY_COMPLETED = "partially_completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EvaluationStatus(StrEnum):
    PENDING = "pending"
    PARTIALLY_GRADED = "partially_graded"
    GRADED = "graded"
    UNAVAILABLE = "unavailable"


class BenchmarkMode(StrEnum):
    DIRECT = "direct"
    MCP = "mcp"
    BROWSER = "browser"


class BenchmarkEngine(StrEnum):
    PERSISTENT_BROWSER = "persistent_browser"
    REST = "rest"


class AIProviderName(StrEnum):
    OPENAI = "openai"
    OLLAMA = "ollama"
    OPENCODE = "opencode"
    CODEX = "codex"


class TimeoutScope(StrEnum):
    INFERENCE = "inference"
    QUESTION = "question"


class ResponseMode(StrEnum):
    IMMEDIATE = "immediate"
    FIXED_DELAY = "fixed_delay"
    TIMEOUT = "timeout"
    ADAPTIVE = "adaptive"
    UNLIMITED_PER_QUESTION = "unlimited_per_question"


class ContextMode(StrEnum):
    INDEPENDENT = "independent"
    CUMULATIVE = "cumulative"


class TimeoutPolicy(StrEnum):
    SKIP = "skip"
    FAIL = "fail"
    ABORT = "abort"


class MultimodalMode(StrEnum):
    NATIVE = "native"
    OCR = "ocr"
    DESCRIPTION = "description"
    DISABLED = "disabled"


class UnsupportedMultimodalPolicy(StrEnum):
    SKIP = "skip"
    FAIL = "fail"
    TEXT_ONLY = "text_only"


class QuestionType(StrEnum):
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    TRUE_FALSE = "true_false"
    TEXT = "text"
    NUMERIC = "numeric"
    SELECT = "select"
    MATCHING = "matching"
    UNSUPPORTED = "unsupported"


class QuestionStatus(StrEnum):
    ANSWERED = "answered"
    TIMEOUT = "timeout"
    INVALID = "invalid"
    ERROR = "error"
    SKIPPED = "skipped"
    UNSUPPORTED = "unsupported"


class GradingSource(StrEnum):
    MOODLE = "moodle"
    MANUAL = "manual"
    KEY_IMPORT = "key_import"


class MoodleAuthMode(StrEnum):
    CREDENTIALS = "credentials"
    PERSISTENT_SESSION = "persistent_session"
    API_TOKEN = "api_token"  # noqa: S105


_LEGACY_AUTH_MODE_MAP: dict[str, str] = {
    "session": MoodleAuthMode.PERSISTENT_SESSION.value,
    "credentials_local": MoodleAuthMode.CREDENTIALS.value,
    "rest_token_local": MoodleAuthMode.API_TOKEN.value,
}


def normalize_auth_mode(value: object) -> object:
    if isinstance(value, str):
        return _LEGACY_AUTH_MODE_MAP.get(value.strip().lower(), value.strip().lower())
    return value


class MoodleConnectionStatus(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    SESSION_EXPIRED = "session_expired"
    AUTHENTICATION_REQUIRED = "authentication_required"
    AWAITING_MANUAL_AUTH = "awaiting_manual_auth"
    ACCESS_DENIED = "access_denied"
    QUIZ_UNAVAILABLE = "quiz_unavailable"


# ---------------------------------------------------------------- configuration


class BenchmarkExecutionConfig(RequestModel):
    question_timeout_ms: int = Field(default=15_000, ge=250, le=3_600_000)
    exam_timeout_ms: int = Field(default=600_000, ge=1_000, le=14_400_000)
    submission_reserve_ms: int = Field(default=500, ge=50, le=60_000)
    timeout_scope: TimeoutScope = TimeoutScope.INFERENCE
    max_retries: int = Field(default=0, ge=0, le=3)
    concurrency: int = Field(default=1, ge=1, le=8)
    response_mode: ResponseMode = ResponseMode.IMMEDIATE
    fixed_delay_ms: int = Field(default=0, ge=0, le=60_000)
    context_mode: ContextMode = ContextMode.INDEPENDENT
    timeout_policy: TimeoutPolicy = TimeoutPolicy.SKIP

    @model_validator(mode="after")
    def _coherent_timeouts(self) -> Self:
        if self.submission_reserve_ms >= self.exam_timeout_ms:
            raise ValueError("submission_reserve_ms must be smaller than exam_timeout_ms")
        return self


class BenchmarkMultimodalConfig(RequestModel):
    enabled: bool = True
    mode: MultimodalMode = MultimodalMode.NATIVE
    preserve_original: bool = True
    cache_enabled: bool = True
    download_concurrency: int = Field(default=4, ge=1, le=16)
    ocr_enabled: bool = False
    screenshot_fallback: bool = True
    unsupported_policy: UnsupportedMultimodalPolicy = UnsupportedMultimodalPolicy.SKIP


class BenchmarkMetricsConfig(RequestModel):
    accuracy: bool = True
    latency: bool = True
    tokens: bool = True
    cost: bool = True
    image_processing: bool = True
    mcp_calls: bool = True


class BenchmarkJobPayload(RequestModel):
    """Payload for ``benchmark.moodle`` jobs.

    Targets must refer to a registered authorized lab instance slug; arbitrary URLs
    or raw Moodle credentials are never accepted in job payloads.
    """

    benchmark_run_id: UUID | None = None
    target: Slug
    quiz_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._\-]+$")
    source_url: str | None = Field(default=None, max_length=1000)
    moodle_attempt_id: str | None = Field(default=None, max_length=64, pattern=r"^[0-9]+$")
    start_page: int | None = Field(default=None, ge=0, le=10_000)
    mode: BenchmarkMode = BenchmarkMode.DIRECT
    engine: BenchmarkEngine = BenchmarkEngine.PERSISTENT_BROWSER
    provider: AIProviderName = AIProviderName.OPENAI
    model: str = Field(min_length=1, max_length=160)
    execution: BenchmarkExecutionConfig = Field(default_factory=BenchmarkExecutionConfig)
    multimodal: BenchmarkMultimodalConfig = Field(default_factory=BenchmarkMultimodalConfig)
    metrics: BenchmarkMetricsConfig = Field(default_factory=BenchmarkMetricsConfig)


class BenchmarkSyncGradesPayload(RequestModel):
    """Payload for ``benchmark.moodle.sync_grades`` jobs (deferred grade fetch only)."""

    benchmark_run_id: UUID
    target: Slug
    quiz_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._\-]+$")
    moodle_attempt_id: str | None = Field(default=None, max_length=64)


class BenchmarkJobResult(RequestModel):
    """Compact summary stored in ``jobs.result`` (full details live in benchmark tables)."""

    benchmark_run_id: UUID | None = None
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    questions_total: int = Field(ge=0)
    questions_answered: int = Field(ge=0)
    duration_ms: int = Field(ge=0)
    accuracy: float | None = Field(default=None, ge=0.0, le=1.0)
    total_score: float | None = None
    max_score: float | None = None
    evidence_dir: str | None = Field(default=None, max_length=300)


# ---------------------------------------------------------------- multimodal protocol


class ContentBlock(RequestModel):
    type: Literal["text", "image", "latex", "table"]
    value: str = Field(max_length=32_000)
    mime_type: str | None = Field(default=None, max_length=100)
    asset_id: str | None = Field(default=None, max_length=128)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)
    size_bytes: int | None = Field(default=None, ge=0)


class QuestionOption(RequestModel):
    id: int = Field(ge=0)
    option_key: str = Field(min_length=8, max_length=64)
    content: list[ContentBlock] = Field(default_factory=list)


class BenchmarkQuestionRecord(RequestModel):
    question_id: str = Field(min_length=1, max_length=128)
    question_key: str = Field(min_length=8, max_length=64)
    question_index: int = Field(ge=0)
    question_type: QuestionType
    content: list[ContentBlock] = Field(default_factory=list)
    options: list[QuestionOption] = Field(default_factory=list)
    has_images: bool = False
    remaining_ms: int | None = Field(default=None, ge=0)
    metadata: dict[str, Any] = Field(default_factory=dict)


class BenchmarkQuestionResultIn(RequestModel):
    question_id: str = Field(min_length=1, max_length=128)
    question_key: str = Field(min_length=8, max_length=64)
    question_index: int = Field(ge=0)
    question_type: QuestionType
    is_visual: bool = False
    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=160)
    raw_response: str | None = Field(default=None, max_length=16_000)
    selected: list[int] = Field(default_factory=list)
    selected_option_keys: list[str] = Field(default_factory=list)
    answer_text: str | None = Field(default=None, max_length=8_000)
    answer_fields: dict[str, str] = Field(default_factory=dict)
    extraction_ms: float = Field(ge=0.0)
    download_ms: float = Field(default=0.0, ge=0.0)
    processing_ms: float = Field(default=0.0, ge=0.0)
    serialization_ms: float = Field(default=0.0, ge=0.0)
    prompt_build_ms: float = Field(default=0.0, ge=0.0)
    inference_ms: float = Field(ge=0.0)
    validation_ms: float = Field(default=0.0, ge=0.0)
    submission_ms: float = Field(ge=0.0)
    total_ms: float = Field(ge=0.0)
    status: QuestionStatus
    error_code: str | None = Field(default=None, max_length=64)
    error_message: str | None = Field(default=None, max_length=1000)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    image_tokens: int | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)
    cost_source: str | None = Field(default=None, max_length=64)
    mcp_calls: int = Field(default=0, ge=0)
    image_count: int = Field(default=0, ge=0)
    image_bytes: int = Field(default=0, ge=0)
    cache_hits: int = Field(default=0, ge=0)
    cache_misses: int = Field(default=0, ge=0)
    # Nullable until evaluated (Moodle deferred review, answer key import, or manual grading).
    correct: bool | None = None
    score: float | None = None
    max_score: float | None = Field(default=None, ge=0.0)
    correct_answer: dict[str, Any] | None = None
    grading_source: GradingSource | None = None
    grading_note: str | None = Field(default=None, max_length=1000)
    graded_at: UtcDateTime | None = None


class BenchmarkQuestionResultView(ResponseModel):
    id: UUID
    run_id: UUID
    attempt_id: UUID | None = None
    question_id: str
    question_key: str
    question_index: int
    question_type: QuestionType
    is_visual: bool
    provider: str
    model: str
    question: BenchmarkQuestionRecord | None = None
    raw_response: str | None = None
    selected: list[int] = Field(default_factory=list)
    selected_option_keys: list[str] = Field(default_factory=list)
    answer_text: str | None = None
    answer_fields: dict[str, str] = Field(default_factory=dict)
    extraction_ms: float
    download_ms: float = 0.0
    processing_ms: float = 0.0
    serialization_ms: float = 0.0
    prompt_build_ms: float = 0.0
    inference_ms: float
    validation_ms: float = 0.0
    submission_ms: float
    total_ms: float
    status: QuestionStatus
    error_code: str | None = None
    error_message: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    image_tokens: int | None = None
    estimated_cost_usd: float | None = None
    cost_source: str | None = None
    mcp_calls: int = 0
    image_count: int = 0
    image_bytes: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    correct: bool | None = None
    score: float | None = None
    max_score: float | None = None
    correct_answer: dict[str, Any] | None = None
    grading_source: GradingSource | None = None
    grading_note: str | None = None
    graded_at: UtcDateTime | None = None


# ---------------------------------------------------------------- metrics


class ModalityMetrics(ResponseModel):
    total: int = 0
    answered: int = 0
    graded: int = 0
    pending_grading: int = 0
    correct: int = 0
    incorrect: int = 0
    partial: int = 0
    skipped: int = 0
    timeouts: int = 0
    invalid: int = 0
    errors: int = 0
    unsupported: int = 0
    accuracy: float | None = None
    score: float | None = None
    max_score: float | None = None
    avg_inference_ms: float | None = None
    avg_total_ms: float | None = None


class BenchmarkMetricsSummary(ResponseModel):
    init_ms: float | None = None
    auth_ms: float | None = None
    exam_total_ms: float | None = None
    avg_extraction_ms: float | None = None
    avg_download_ms: float | None = None
    avg_processing_ms: float | None = None
    avg_serialization_ms: float | None = None
    avg_prompt_build_ms: float | None = None
    avg_inference_ms: float | None = None
    avg_validation_ms: float | None = None
    avg_submission_ms: float | None = None
    avg_total_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    p99_ms: float | None = None
    total_questions: int = 0
    answered: int = 0
    skipped: int = 0
    timeouts: int = 0
    invalid: int = 0
    errors: int = 0
    unsupported: int = 0
    graded_questions: int = 0
    pending_grading_questions: int = 0
    correct: int = 0
    incorrect: int = 0
    partial: int = 0
    accuracy: float | None = None
    total_score: float | None = None
    max_score: float | None = None
    score_pct: float | None = None
    textual: ModalityMetrics = Field(default_factory=ModalityMetrics)
    visual: ModalityMetrics = Field(default_factory=ModalityMetrics)
    input_tokens: int | None = None
    output_tokens: int | None = None
    image_tokens: int | None = None
    estimated_cost_usd: float | None = None
    cost_source: str | None = None
    mcp_calls: int = 0
    image_count: int = 0
    image_bytes: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    provider: str | None = None
    model: str | None = None
    mode: str | None = None
    engine: str | None = None
    agent_version: str | None = None
    connector_version: str | None = None


# ---------------------------------------------------------------- targets


class BenchmarkTargetCreateRequest(RequestModel):
    """Register an authorized Moodle connection. Never accepts passwords, cookies, or tokens."""

    slug: Slug
    label: str = Field(min_length=1, max_length=120)
    base_url: str = Field(min_length=8, max_length=500)
    allowed_hosts: list[str] = Field(default_factory=list, max_length=10)
    auth_mode: MoodleAuthMode = MoodleAuthMode.PERSISTENT_SESSION
    worker_id: UUID | None = None
    account_label: str | None = Field(default=None, max_length=120)
    is_default: bool = False
    enabled: bool = True
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("auth_mode", mode="before")
    @classmethod
    def _normalize_auth_mode(cls, value: object) -> object:
        return normalize_auth_mode(value)

    @field_validator("base_url")
    @classmethod
    def _valid_url(cls, value: str) -> str:
        lower = value.lower()
        if not (
            lower.startswith("https://")
            or lower.startswith("http://127.0.0.1")
            or lower.startswith("http://localhost")
        ):
            raise ValueError(
                "base_url must use https:// (or http://localhost / 127.0.0.1 for local labs)"
            )
        return value.rstrip("/")


class BenchmarkTargetStatusUpdateRequest(RequestModel):
    """Update connection health/status without transmitting any credentials or cookies."""

    connection_status: MoodleConnectionStatus
    status_detail: str | None = Field(default=None, max_length=500)
    last_verified_at: UtcDateTime | None = None


class BenchmarkTargetView(ResponseModel):
    id: UUID
    slug: str
    label: str
    base_url: str
    allowed_hosts: list[str]
    auth_mode: MoodleAuthMode
    worker_id: UUID | None = None
    account_label: str | None = None
    is_default: bool = False
    connection_status: MoodleConnectionStatus = MoodleConnectionStatus.DISCONNECTED
    status_detail: str | None = None
    last_verified_at: UtcDateTime | None = None
    enabled: bool
    notes: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class BenchmarkTargetListResponse(ResponseModel):
    items: list[BenchmarkTargetView]


class BenchmarkUserDefaults(ResponseModel):
    """Per-user default benchmark configuration used when launching via URL or minimal commands."""

    default_target: Slug | None = None
    mode: BenchmarkMode = BenchmarkMode.DIRECT
    engine: BenchmarkEngine = BenchmarkEngine.PERSISTENT_BROWSER
    provider: AIProviderName = AIProviderName.OPENAI
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=160)
    execution: BenchmarkExecutionConfig = Field(default_factory=BenchmarkExecutionConfig)
    multimodal: BenchmarkMultimodalConfig = Field(default_factory=BenchmarkMultimodalConfig)
    metrics: BenchmarkMetricsConfig = Field(default_factory=BenchmarkMetricsConfig)
    updated_at: UtcDateTime | None = None


class BenchmarkUserDefaultsUpdateRequest(RequestModel):
    """``PUT /api/v1/benchmarks/defaults`` (admin)."""

    default_target: Slug | None = None
    mode: BenchmarkMode = BenchmarkMode.DIRECT
    engine: BenchmarkEngine = BenchmarkEngine.PERSISTENT_BROWSER
    provider: AIProviderName = AIProviderName.OPENAI
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=160)
    execution: BenchmarkExecutionConfig = Field(default_factory=BenchmarkExecutionConfig)
    multimodal: BenchmarkMultimodalConfig = Field(default_factory=BenchmarkMultimodalConfig)
    metrics: BenchmarkMetricsConfig = Field(default_factory=BenchmarkMetricsConfig)


class BenchmarkResolveUrlRequest(RequestModel):
    """``POST /api/v1/benchmarks/resolve-url`` (admin)."""

    url: str = Field(min_length=10, max_length=1000)


class BenchmarkResolveUrlResponse(ResponseModel):
    """Result of parsing a Moodle link and checking registered authorized connections."""

    parsed: ParsedMoodleQuizUrl
    registered: bool
    target: BenchmarkTargetView | None = None
    matching_targets: list[BenchmarkTargetView] = Field(default_factory=list)
    requires_account_selection: bool = False
    recommended_action: Literal["run", "resume", "sync_grades", "select_account", "register_target"]
    existing_run_id: UUID | None = None
    message: str


# ---------------------------------------------------------------- benchmark runs & API


class BenchmarkCreateRequest(RequestModel):
    """``POST /api/v1/benchmarks`` (admin). Creates a benchmark run + queues a worker job.

    Accepts either explicit ``target`` + ``quiz_id`` or a direct authorized ``moodle_url``.
    Any omitted execution/provider fields inherit the user's saved defaults.
    """

    target: Slug | None = None
    quiz_id: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._\-]+$"
    )
    moodle_url: str | None = Field(default=None, min_length=10, max_length=1000)
    moodle_attempt_id: str | None = Field(default=None, max_length=64, pattern=r"^[0-9]+$")
    mode: BenchmarkMode | None = None
    engine: BenchmarkEngine | None = None
    provider: AIProviderName | None = None
    model: str | None = Field(default=None, min_length=1, max_length=160)
    execution: BenchmarkExecutionConfig | None = None
    multimodal: BenchmarkMultimodalConfig | None = None
    metrics: BenchmarkMetricsConfig | None = None
    priority: int = Field(default=50, ge=0, le=100)
    idempotency_key: IdempotencyKey | None = None

    @model_validator(mode="after")
    def _has_source(self) -> Self:
        if self.moodle_url is None and (self.target is None or self.quiz_id is None):
            raise ValueError("provide either moodle_url or both target and quiz_id")
        return self


class BenchmarkProgress(ResponseModel):
    current_question: int = 0
    total_questions: int | None = None
    answered: int = 0
    skipped: int = 0
    timeouts: int = 0
    errors: int = 0
    remaining_ms: int | None = None
    phase: str = "queued"
    updated_at: UtcDateTime | None = None


class BenchmarkAttemptView(ResponseModel):
    id: UUID
    run_id: UUID
    attempt_number: int
    moodle_attempt_id: str | None = None
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    raw_score: float | None = None
    max_score: float | None = None
    started_at: UtcDateTime | None = None
    finished_at: UtcDateTime | None = None
    graded_at: UtcDateTime | None = None


class BenchmarkRunView(ResponseModel):
    id: UUID
    job_id: UUID | None = None
    target_id: UUID
    target_slug: str
    quiz_id: str
    mode: BenchmarkMode
    engine: BenchmarkEngine
    provider: str
    model: str
    config: dict[str, Any]
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    progress: BenchmarkProgress = Field(default_factory=BenchmarkProgress)
    metrics: BenchmarkMetricsSummary = Field(default_factory=BenchmarkMetricsSummary)
    error_message: str | None = None
    started_at: UtcDateTime | None = None
    finished_at: UtcDateTime | None = None
    graded_at: UtcDateTime | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class BenchmarkRunListResponse(ResponseModel):
    items: list[BenchmarkRunView]


class BenchmarkResultsResponse(ResponseModel):
    run: BenchmarkRunView
    attempts: list[BenchmarkAttemptView] = Field(default_factory=list)
    questions: list[BenchmarkQuestionRecord] = Field(default_factory=list)
    results: list[BenchmarkQuestionResultView] = Field(default_factory=list)


class BenchmarkEventIn(RequestModel):
    event_uid: str = Field(min_length=8, max_length=128)
    event_type: Slug
    payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: UtcDateTime | None = None


class BenchmarkEventView(ResponseModel):
    id: UUID
    run_id: UUID
    event_uid: str
    event_type: str
    payload: dict[str, Any]
    created_at: UtcDateTime


class BenchmarkEventListResponse(ResponseModel):
    items: list[BenchmarkEventView]


class BenchmarkCancelRequest(RequestModel):
    reason: str | None = Field(default=None, max_length=500)


class BenchmarkSyncGradesRequest(RequestModel):
    """Triggers a deferred Moodle grade sync job without re-running the exam."""

    moodle_attempt_id: str | None = Field(default=None, max_length=64)


class BenchmarkSyncGradesResponse(ResponseModel):
    run_id: UUID
    job_id: UUID
    status: str


# ---------------------------------------------------------------- worker sync (outbox)


class BenchmarkWorkerSyncRequest(RequestModel):
    """Idempotent batch sync from local worker outbox to FastAPI."""

    attempt_number: int = Field(default=1, ge=1)
    moodle_attempt_id: str | None = Field(default=None, max_length=64)
    execution_status: ExecutionStatus | None = None
    evaluation_status: EvaluationStatus | None = None
    progress: dict[str, Any] | None = None
    metrics: dict[str, Any] | None = None
    error_message: str | None = Field(default=None, max_length=2000)
    questions: list[BenchmarkQuestionRecord] = Field(default_factory=list, max_length=100)
    results: list[BenchmarkQuestionResultIn] = Field(default_factory=list, max_length=100)
    events: list[BenchmarkEventIn] = Field(default_factory=list, max_length=200)
    raw_score: float | None = None
    max_score: float | None = None


class BenchmarkWorkerSyncAck(ResponseModel):
    run_id: UUID
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    synced_questions: int
    synced_results: int
    synced_events: int


# ---------------------------------------------------------------- deferred / manual grading


class AnswerKeyEntry(RequestModel):
    """Correct answer specification keyed by question_key, question_id, or question_index."""

    question_key: str | None = Field(default=None, min_length=8, max_length=64)
    question_id: str | None = Field(default=None, min_length=1, max_length=128)
    question_index: int | None = Field(default=None, ge=0)
    correct_option_keys: list[str] = Field(default_factory=list)
    correct_option_ids: list[int] = Field(default_factory=list)
    correct_text: str | None = Field(default=None, max_length=4000)
    accepted_texts: list[str] = Field(default_factory=list)
    numeric_value: float | None = None
    numeric_tolerance: float = Field(default=0.0, ge=0.0)
    correct_fields: dict[str, str] = Field(default_factory=dict)
    max_score: float = Field(default=1.0, gt=0.0)
    partial_credit: bool = True
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _has_locator(self) -> Self:
        if self.question_key is None and self.question_id is None and self.question_index is None:
            raise ValueError("one of question_key, question_id, or question_index is required")
        return self


class ManualAnswerKeyImportRequest(RequestModel):
    entries: list[AnswerKeyEntry] = Field(min_length=1, max_length=500)
    source: GradingSource = GradingSource.KEY_IMPORT


class ManualQuestionGrade(RequestModel):
    question_id: str = Field(min_length=1, max_length=128)
    correct: bool | None = None
    score: float | None = None
    max_score: float | None = Field(default=None, gt=0.0)
    correct_answer: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=1000)


class ManualGradeUpdateRequest(RequestModel):
    grades: list[ManualQuestionGrade] = Field(min_length=1, max_length=500)
    evaluation_status: EvaluationStatus | None = None
    source: GradingSource = GradingSource.MANUAL


class BenchmarkComparisonRow(ResponseModel):
    run_id: UUID
    target_slug: str
    quiz_id: str
    mode: BenchmarkMode
    provider: str
    model: str
    execution_status: ExecutionStatus
    evaluation_status: EvaluationStatus
    accuracy: float | None = None
    score_pct: float | None = None
    total_score: float | None = None
    max_score: float | None = None
    avg_inference_ms: float | None = None
    p50_ms: float | None = None
    p95_ms: float | None = None
    textual_accuracy: float | None = None
    visual_accuracy: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    created_at: UtcDateTime


class BenchmarkCompareResponse(ResponseModel):
    items: list[BenchmarkComparisonRow]
