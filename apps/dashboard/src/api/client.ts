import type {
  ApiErrorEnvelope,
  ArtifactListResponse,
  HealthResponse,
  JobCancelRequest,
  JobCreateRequest,
  JobDecisionRequest,
  JobListResponse,
  JobStatus,
  JobView,
  StatusResponse,
  WorkerListResponse,
  WorkerRegisterRequest,
  WorkerRegisterResponse,
} from "./types";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, code: string, message: string, requestId: string | null = null) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

export function normalizeBaseUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, "");
}

export interface PonkiApiClient {
  readonly baseUrl: string;
  health(): Promise<HealthResponse>;
  status(): Promise<StatusResponse>;
  listWorkers(): Promise<WorkerListResponse>;
  registerWorker(body: WorkerRegisterRequest): Promise<WorkerRegisterResponse>;
  listJobs(params?: {
    status?: JobStatus;
    limit?: number;
    cursor?: string;
  }): Promise<JobListResponse>;
  getJob(jobId: string): Promise<JobView>;
  createJob(body: JobCreateRequest): Promise<JobView>;
  cancelJob(jobId: string, body?: JobCancelRequest): Promise<JobView>;
  listArtifacts(jobId: string): Promise<ArtifactListResponse>;
  approveJob(jobId: string, body: JobDecisionRequest): Promise<JobView>;
  rejectJob(jobId: string, body: JobDecisionRequest): Promise<JobView>;
}

export function createApiClient(baseUrl: string, token: string): PonkiApiClient {
  const root = normalizeBaseUrl(baseUrl);

  async function request<T>(
    path: string,
    init: { method?: string; body?: unknown; auth?: boolean } = {},
  ): Promise<T> {
    const headers: Record<string, string> = {
      Accept: "application/json",
    };
    if (init.auth !== false) {
      headers.Authorization = `Bearer ${token}`;
    }
    if (init.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    let response: Response;
    try {
      response = await fetch(`${root}${path}`, {
        method: init.method ?? "GET",
        headers,
        body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      });
    } catch {
      throw new ApiClientError(
        0,
        "NETWORK_ERROR",
        "No se pudo conectar con la API. Revisa la URL, CORS o que el servidor esté activo.",
      );
    }

    const requestId = response.headers.get("X-Request-ID");
    const text = await response.text();
    let parsed: unknown = null;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = null;
      }
    }

    if (!response.ok) {
      const envelope = parsed as Partial<ApiErrorEnvelope> | null;
      const code = envelope?.error?.code ?? `HTTP_${response.status}`;
      const message =
        envelope?.error?.message ??
        (response.status === 401
          ? "Token inválido o revocado."
          : response.status === 403
            ? "Este token no tiene permisos de administrador."
            : `Error HTTP ${response.status}.`);
      throw new ApiClientError(response.status, code, message, envelope?.error?.request_id ?? requestId);
    }

    return parsed as T;
  }

  return {
    baseUrl: root,
    health: () => request<HealthResponse>("/health", { auth: false }),
    status: () => request<StatusResponse>("/api/v1/status"),
    listWorkers: () => request<WorkerListResponse>("/api/v1/workers"),
    registerWorker: (body) =>
      request<WorkerRegisterResponse>("/api/v1/workers/register", { method: "POST", body }),
    listJobs: (params) => {
      const query = new URLSearchParams();
      if (params?.status) query.set("status", params.status);
      if (params?.limit) query.set("limit", String(params.limit));
      if (params?.cursor) query.set("cursor", params.cursor);
      const suffix = query.toString() ? `?${query.toString()}` : "";
      return request<JobListResponse>(`/api/v1/jobs${suffix}`);
    },
    getJob: (jobId) => request<JobView>(`/api/v1/jobs/${encodeURIComponent(jobId)}`),
    createJob: (body) => request<JobView>("/api/v1/jobs", { method: "POST", body }),
    cancelJob: (jobId, body) =>
      request<JobView>(`/api/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
        method: "POST",
        body: body ?? {},
      }),
    listArtifacts: (jobId) =>
      request<ArtifactListResponse>(`/api/v1/jobs/${encodeURIComponent(jobId)}/artifacts`),
    approveJob: (jobId, body) =>
      request<JobView>(`/api/v1/jobs/${encodeURIComponent(jobId)}/approve`, {
        method: "POST",
        body,
      }),
    rejectJob: (jobId, body) =>
      request<JobView>(`/api/v1/jobs/${encodeURIComponent(jobId)}/reject`, {
        method: "POST",
        body,
      }),
  };
}
