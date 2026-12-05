/**
 * TypeScript mirrors of packages/contracts/src/ponki_contracts/*.py.
 * Never invent fields that the API does not return.
 */

export type Capability = "echo" | "agent_codex" | "agent_opencode";

export type JobType = "echo" | "agent_codex" | "agent_opencode";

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
