import type {
  ApiErrorEnvelope,
  ArtifactListResponse,
  QuizCompareResponse,
  QuizCreateRequest,
  QuizMetricsSummary,
  QuizResolveUrlResponse,
  QuizResultsResponse,
  QuizRunListResponse,
  QuizRunView,
  QuizSyncGradesResponse,
  QuizTargetCreateRequest,
  QuizTargetListResponse,
  QuizTargetStatusUpdateRequest,
  QuizTargetView,
  QuizUserDefaults,
  QuizUserDefaultsUpdateRequest,
  SessionCreateResponse,
  HealthResponse,
  JobCancelRequest,
  JobCreateRequest,
  JobDecisionRequest,
  JobListResponse,
  JobStatus,
  JobView,
  ManualAnswerKeyImportRequest,
  ManualGradeUpdateRequest,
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
  createSession(code: string): Promise<SessionCreateResponse>;
  logout(): Promise<{ revoked: number }>;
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
  listQuizTargets(): Promise<QuizTargetListResponse>;
  registerQuizTarget(body: QuizTargetCreateRequest): Promise<QuizTargetView>;
  updateQuizTargetStatus(
    slug: string,
    body: QuizTargetStatusUpdateRequest,
  ): Promise<QuizTargetView>;
  getQuizDefaults(): Promise<QuizUserDefaults>;
  updateQuizDefaults(body: QuizUserDefaultsUpdateRequest): Promise<QuizUserDefaults>;
  resolveQuizUrl(url: string): Promise<QuizResolveUrlResponse>;
  listQuizzes(): Promise<QuizRunListResponse>;
  createQuizRun(body: QuizCreateRequest): Promise<QuizRunView>;
  getQuizRun(runId: string): Promise<QuizRunView>;
  cancelQuizRun(runId: string, reason?: string): Promise<QuizRunView>;
  getQuizResults(runId: string): Promise<QuizResultsResponse>;
  getQuizMetrics(runId: string): Promise<QuizMetricsSummary>;
  compareQuizzes(params?: { quiz_id?: string; target?: string }): Promise<QuizCompareResponse>;
  syncQuizGrades(runId: string): Promise<QuizSyncGradesResponse>;
  importQuizAnswerKeys(
    runId: string,
    body: ManualAnswerKeyImportRequest,
  ): Promise<QuizResultsResponse>;
  manualGradeQuiz(
    runId: string,
    body: ManualGradeUpdateRequest,
  ): Promise<QuizResultsResponse>;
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
        (envelope?.error?.message === "administrator token required"
          ? "Esta sesión no puede emitir credenciales. Hazlo en tu PC con `ponki worker register`."
          : envelope?.error?.message) ??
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
    createSession: (code) =>
      request<SessionCreateResponse>("/api/v1/auth/sessions", {
        method: "POST",
        body: { code },
        auth: false,
      }),
    logout: () => request<{ revoked: number }>("/api/v1/auth/logout", { method: "POST" }),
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
    listQuizTargets: () => request<QuizTargetListResponse>("/api/v1/quizzes/targets"),
    registerQuizTarget: (body) =>
      request<QuizTargetView>("/api/v1/quizzes/targets", { method: "POST", body }),
    updateQuizTargetStatus: (slug, body) =>
      request<QuizTargetView>(
        `/api/v1/quizzes/targets/${encodeURIComponent(slug)}/status`,
        { method: "POST", body },
      ),
    getQuizDefaults: () => request<QuizUserDefaults>("/api/v1/quizzes/defaults"),
    updateQuizDefaults: (body) =>
      request<QuizUserDefaults>("/api/v1/quizzes/defaults", { method: "PUT", body }),
    resolveQuizUrl: (url) =>
      request<QuizResolveUrlResponse>("/api/v1/quizzes/resolve-url", {
        method: "POST",
        body: { url },
      }),
    listQuizzes: () => request<QuizRunListResponse>("/api/v1/quizzes"),
    createQuizRun: (body) =>
      request<QuizRunView>("/api/v1/quizzes", { method: "POST", body }),
    getQuizRun: (runId) =>
      request<QuizRunView>(`/api/v1/quizzes/${encodeURIComponent(runId)}`),
    cancelQuizRun: (runId, reason) =>
      request<QuizRunView>(`/api/v1/quizzes/${encodeURIComponent(runId)}/cancel`, {
        method: "POST",
        body: reason ? { reason } : {},
      }),
    getQuizResults: (runId) =>
      request<QuizResultsResponse>(
        `/api/v1/quizzes/${encodeURIComponent(runId)}/results`,
      ),
    getQuizMetrics: (runId) =>
      request<QuizMetricsSummary>(
        `/api/v1/quizzes/${encodeURIComponent(runId)}/metrics`,
      ),
    compareQuizzes: (params) => {
      const q = new URLSearchParams();
      if (params?.quiz_id) q.set("quiz_id", params.quiz_id);
      if (params?.target) q.set("target", params.target);
      const suffix = q.toString() ? `?${q.toString()}` : "";
      return request<QuizCompareResponse>(`/api/v1/quizzes/compare${suffix}`);
    },
    syncQuizGrades: (runId) =>
      request<QuizSyncGradesResponse>(
        `/api/v1/quizzes/${encodeURIComponent(runId)}/sync-grades`,
        { method: "POST", body: {} },
      ),
    importQuizAnswerKeys: (runId, body) =>
      request<QuizResultsResponse>(
        `/api/v1/quizzes/${encodeURIComponent(runId)}/answer-keys`,
        { method: "POST", body },
      ),
    manualGradeQuiz: (runId, body) =>
      request<QuizResultsResponse>(
        `/api/v1/quizzes/${encodeURIComponent(runId)}/grade`,
        { method: "POST", body },
      ),
  };
}
