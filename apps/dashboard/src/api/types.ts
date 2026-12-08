/**
 * TypeScript mirrors of packages/contracts/src/ponki_contracts/*.py.
 * Never invent fields that the API does not return.
 */

export type Capability = "echo" | "agent_codex" | "agent_opencode" | "benchmark_moodle";

export type JobType =
  | "echo"
  | "agent_codex"
  | "agent_opencode"
  | "benchmark.moodle"
  | "benchmark.moodle.sync_grades";

export type JobStatus =
  | "QUEUED"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "COMPLETED"
  | "REJECTED"
  | "FAILED"
  | "CANCELLED";

export type AgentMode = "read_only" | "workspace_write";

export interface HealthResponse {
  status: "ok";
}

export interface StatusResponse {
  api_version: string;
  contracts_version: string;
  database: "ok" | "unavailable";
  server_time: string;
  workers_online: number;
  jobs_by_status: Record<string, number>;
}

export interface WorkerView {
  id: string;
  name: string;
  capabilities: Capability[];
  enabled: boolean;
  online: boolean;
  last_heartbeat: string | null;
  created_at: string;
}

export interface WorkerListResponse {
  items: WorkerView[];
}

export interface WorkerRegisterRequest {
  name: string;
  capabilities: Capability[];
  token_ttl_days?: number;
}

export interface WorkerRegisterResponse {
  worker: WorkerView;
  token: string;
  token_expires_at: string;
}

export interface JobErrorInfo {
  code: string;
  message: string;
  retryable: boolean;
}

export interface JobView {
  id: string;
  type: JobType;
  status: JobStatus;
  priority: number;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  result_sha256: string | null;
  error: JobErrorInfo | null;
  required_capabilities: Capability[];
  assigned_worker_id: string | null;
  attempts: number;
  max_attempts: number;
  idempotency_key: string | null;
  scheduled_at: string;
  deadline_at: string | null;
  lease_expires_at: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface JobListResponse {
  items: JobView[];
  next_cursor: string | null;
}

export interface JobCreateRequest {
  type: JobType;
  payload: Record<string, unknown>;
  priority?: number;
  max_attempts?: number;
  idempotency_key?: string;
}

export interface JobCancelRequest {
  reason?: string;
}

export interface JobDecisionRequest {
  subject_sha256: string;
  note?: string;
}

export interface ArtifactView {
  id: string;
  job_id: string;
  name: string;
  media_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
}

export interface ArtifactListResponse {
  items: ArtifactView[];
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    request_id?: string;
    details?: unknown;
  };
}

// ---------------------------------------------------------------- benchmarks

export type ExecutionStatus =
  | "pending"
  | "running"
  | "completed"
  | "partially_completed"
  | "failed"
  | "cancelled";

export type EvaluationStatus = "pending" | "partially_graded" | "graded" | "unavailable";

export type BenchmarkMode = "direct" | "mcp" | "browser";
export type BenchmarkEngine = "persistent_browser" | "rest";
export type AIProviderName = "openai" | "ollama" | "opencode" | "codex";
export type ContextMode = "independent" | "cumulative";
export type TimeoutPolicy = "skip" | "fail" | "abort";
export type ResponseMode =
  | "immediate"
  | "fixed_delay"
  | "timeout"
  | "adaptive"
  | "unlimited_per_question";
export type MultimodalMode = "native" | "ocr" | "description" | "disabled";
export type MoodleAuthMode = "credentials" | "persistent_session" | "api_token";
export type MoodleConnectionStatus =
  | "connected"
  | "disconnected"
  | "session_expired"
  | "authentication_required"
  | "awaiting_manual_auth"
  | "access_denied"
  | "quiz_unavailable";
export type GradingSource = "moodle" | "manual" | "key_import";

export interface ContentBlock {
  type: "text" | "image" | "latex" | "table";
  value: string;
  mime_type?: string | null;
  asset_id?: string | null;
  sha256?: string | null;
  width?: number | null;
  height?: number | null;
  size_bytes?: number | null;
}

export interface QuestionOption {
  id: number;
  option_key: string;
  content: ContentBlock[];
}

export interface BenchmarkQuestionRecord {
  question_id: string;
  question_key: string;
  question_index: number;
  question_type: string;
  content: ContentBlock[];
  options: QuestionOption[];
  has_images: boolean;
  remaining_ms: number | null;
  metadata: Record<string, unknown>;
}

export interface BenchmarkQuestionResultView {
  id: string;
  run_id: string;
  attempt_id: string | null;
  question_id: string;
  question_key: string;
  question_index: number;
  question_type: string;
  is_visual: boolean;
  provider: string;
  model: string;
  question: BenchmarkQuestionRecord | null;
  raw_response: string | null;
  selected: number[];
  selected_option_keys: string[];
  answer_text: string | null;
  answer_fields: Record<string, string>;
  extraction_ms: number;
  download_ms: number;
  processing_ms: number;
  serialization_ms: number;
  prompt_build_ms?: number;
  inference_ms: number;
  validation_ms?: number;
  submission_ms: number;
  total_ms: number;
  status: string;
  error_code: string | null;
  error_message: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  image_tokens: number | null;
  estimated_cost_usd: number | null;
  cost_source: string | null;
  mcp_calls: number;
  image_count: number;
  image_bytes: number;
  cache_hits: number;
  cache_misses: number;
  correct: boolean | null;
  score: number | null;
  max_score: number | null;
  correct_answer: Record<string, unknown> | null;
  grading_source: GradingSource | null;
  grading_note: string | null;
  graded_at: string | null;
}

export interface ModalityMetrics {
  total: number;
  answered: number;
  graded: number;
  pending_grading: number;
  correct: number;
  incorrect: number;
  partial: number;
  skipped: number;
  timeouts: number;
  invalid: number;
  errors: number;
  unsupported: number;
  accuracy: number | null;
  score: number | null;
  max_score: number | null;
  avg_inference_ms: number | null;
  avg_total_ms: number | null;
}

export interface BenchmarkMetricsSummary {
  init_ms: number | null;
  auth_ms: number | null;
  exam_total_ms: number | null;
  avg_extraction_ms: number | null;
  avg_download_ms: number | null;
  avg_processing_ms: number | null;
  avg_serialization_ms: number | null;
  avg_prompt_build_ms?: number | null;
  avg_inference_ms: number | null;
  avg_validation_ms?: number | null;
  avg_submission_ms: number | null;
  avg_total_ms: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
  total_questions: number;
  answered: number;
  skipped: number;
  timeouts: number;
  invalid: number;
  errors: number;
  unsupported: number;
  graded_questions: number;
  pending_grading_questions: number;
  correct: number;
  incorrect: number;
  partial: number;
  accuracy: number | null;
  total_score: number | null;
  max_score: number | null;
  score_pct: number | null;
  textual: ModalityMetrics;
  visual: ModalityMetrics;
  input_tokens: number | null;
  output_tokens: number | null;
  image_tokens: number | null;
  estimated_cost_usd: number | null;
  cost_source: string | null;
  mcp_calls: number;
  image_count: number;
  image_bytes: number;
  cache_hits: number;
  cache_misses: number;
  provider: string | null;
  model: string | null;
  mode: string | null;
  engine: string | null;
  agent_version: string | null;
  connector_version: string | null;
}

export interface BenchmarkTargetCreateRequest {
  slug: string;
  label: string;
  base_url: string;
  allowed_hosts?: string[];
  auth_mode?: MoodleAuthMode;
  worker_id?: string | null;
  account_label?: string | null;
  is_default?: boolean;
  enabled?: boolean;
  notes?: string | null;
}

export interface BenchmarkTargetStatusUpdateRequest {
  connection_status: MoodleConnectionStatus;
  status_detail?: string | null;
}

export interface BenchmarkTargetView {
  id: string;
  slug: string;
  label: string;
  base_url: string;
  allowed_hosts: string[];
  auth_mode: MoodleAuthMode;
  worker_id: string | null;
  account_label: string | null;
  is_default: boolean;
  connection_status: MoodleConnectionStatus;
  status_detail: string | null;
  last_verified_at: string | null;
  enabled: boolean;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface BenchmarkTargetListResponse {
  items: BenchmarkTargetView[];
}

export interface BenchmarkProgress {
  current_question: number;
  total_questions: number | null;
  answered: number;
  skipped: number;
  timeouts: number;
  errors: number;
  remaining_ms: number | null;
  phase: string;
  updated_at: string | null;
}

export interface BenchmarkRunView {
  id: string;
  job_id: string | null;
  target_id: string;
  target_slug: string;
  quiz_id: string;
  mode: BenchmarkMode;
  engine: BenchmarkEngine;
  provider: string;
  model: string;
  config: Record<string, unknown>;
  execution_status: ExecutionStatus;
  evaluation_status: EvaluationStatus;
  progress: BenchmarkProgress;
  metrics: BenchmarkMetricsSummary;
  error_message: string | null;
  started_at: string | null;
  finished_at: string | null;
  graded_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface BenchmarkRunListResponse {
  items: BenchmarkRunView[];
}

export interface ParsedMoodleQuizUrl {
  normalized_url: string;
  scheme: "http" | "https";
  host: string;
  port: number | null;
  base_path: string;
  page_kind: "view" | "attempt" | "summary" | "review" | "startattempt";
  quiz_id: string | null;
  quiz_id_param: "id" | "cmid" | "q" | null;
  attempt_id: string | null;
  page: number | null;
}

export interface BenchmarkResolveUrlResponse {
  parsed: ParsedMoodleQuizUrl;
  registered: boolean;
  target: BenchmarkTargetView | null;
  matching_targets: BenchmarkTargetView[];
  requires_account_selection: boolean;
  recommended_action: "run" | "resume" | "sync_grades" | "select_account" | "register_target";
  existing_run_id: string | null;
  message: string;
}

export interface BenchmarkUserDefaults {
  default_target: string | null;
  mode: BenchmarkMode;
  engine: BenchmarkEngine;
  provider: AIProviderName;
  model: string;
  execution: {
    question_timeout_ms: number;
    exam_timeout_ms: number;
    submission_reserve_ms?: number;
    response_mode: ResponseMode;
    context_mode: ContextMode;
    concurrency: number;
    timeout_policy: TimeoutPolicy;
  };
  multimodal: {
    enabled: boolean;
    mode: MultimodalMode;
    preserve_original: boolean;
    cache_enabled: boolean;
    ocr_enabled: boolean;
    screenshot_fallback: boolean;
  };
  updated_at?: string | null;
}

export type BenchmarkUserDefaultsUpdateRequest = Omit<BenchmarkUserDefaults, "updated_at">;

export interface BenchmarkCreateRequest {
  target?: string;
  quiz_id?: string;
  moodle_url?: string;
  moodle_attempt_id?: string;
  mode?: BenchmarkMode;
  engine?: BenchmarkEngine;
  provider?: AIProviderName;
  model?: string;
  execution?: {
    question_timeout_ms: number;
    exam_timeout_ms: number;
    submission_reserve_ms?: number;
    response_mode: ResponseMode;
    context_mode: ContextMode;
    concurrency: number;
    timeout_policy: TimeoutPolicy;
  };
  multimodal?: {
    enabled: boolean;
    mode: MultimodalMode;
    preserve_original: boolean;
    cache_enabled: boolean;
    ocr_enabled: boolean;
    screenshot_fallback: boolean;
  };
}

export interface BenchmarkAttemptView {
  id: string;
  run_id: string;
  attempt_number: number;
  moodle_attempt_id: string | null;
  execution_status: ExecutionStatus;
  evaluation_status: EvaluationStatus;
  raw_score: number | null;
  max_score: number | null;
  started_at: string | null;
  finished_at: string | null;
  graded_at: string | null;
}

export interface BenchmarkResultsResponse {
  run: BenchmarkRunView;
  attempts: BenchmarkAttemptView[];
  questions: BenchmarkQuestionRecord[];
  results: BenchmarkQuestionResultView[];
}

export interface BenchmarkComparisonRow {
  run_id: string;
  target_slug: string;
  quiz_id: string;
  mode: BenchmarkMode;
  provider: string;
  model: string;
  execution_status: ExecutionStatus;
  evaluation_status: EvaluationStatus;
  accuracy: number | null;
  score_pct: number | null;
  total_score: number | null;
  max_score: number | null;
  avg_inference_ms: number | null;
  p50_ms: number | null;
  p95_ms: number | null;
  textual_accuracy: number | null;
  visual_accuracy: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
  created_at: string;
}

export interface BenchmarkCompareResponse {
  items: BenchmarkComparisonRow[];
}

export interface BenchmarkSyncGradesResponse {
  run_id: string;
  job_id: string;
  status: string;
}

export interface ManualGradeUpdateRequest {
  grades: Array<{
    question_id: string;
    correct?: boolean | null;
    score?: number | null;
    max_score?: number | null;
    correct_answer?: Record<string, unknown> | null;
    note?: string | null;
  }>;
  evaluation_status?: EvaluationStatus | null;
  source?: GradingSource;
}

export interface ManualAnswerKeyImportRequest {
  entries: Array<Record<string, unknown>>;
  source?: GradingSource;
}
