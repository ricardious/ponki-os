import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError, createApiClient } from "../api/client";
import type {
  ArtifactListResponse,
  JobListResponse,
  JobView,
  StatusResponse,
  WorkerListResponse,
  WorkerRegisterResponse,
} from "../api/types";
import { App } from "../App";

const DIGEST = "a".repeat(64);
const NOW = "2026-12-05T19:00:00Z";

const STATUS_OK: StatusResponse = {
  api_version: "0.2.0",
  contracts_version: "0.2.0",
  database: "ok",
  server_time: NOW,
  workers_online: 1,
  jobs_by_status: {
    QUEUED: 1,
    WAITING_APPROVAL: 1,
    COMPLETED: 2,
  },
};

const WORKERS: WorkerListResponse = {
  items: [
    {
      id: "11111111-1111-1111-1111-111111111111",
      name: "mi-pc",
      capabilities: ["echo", "agent_opencode"],
      enabled: true,
      online: true,
      last_heartbeat: NOW,
      created_at: NOW,
    },
  ],
};

const WAITING_JOB: JobView = {
  id: "22222222-2222-2222-2222-222222222222",
  type: "agent_opencode",
  status: "WAITING_APPROVAL",
  priority: 50,
  payload: { prompt: "Resumir logs", mode: "read_only", requires_approval: true },
  result: { summary: "Resumen listo para revisar", duration_ms: 1200 },
  result_sha256: DIGEST,
  error: null,
  required_capabilities: ["agent_opencode"],
  assigned_worker_id: "11111111-1111-1111-1111-111111111111",
  attempts: 1,
  max_attempts: 1,
  idempotency_key: null,
  scheduled_at: NOW,
  deadline_at: null,
  lease_expires_at: null,
  created_at: NOW,
  updated_at: NOW,
  completed_at: null,
};

const QUEUED_JOB: JobView = {
  ...WAITING_JOB,
  id: "33333333-3333-3333-3333-333333333333",
  type: "echo",
  status: "QUEUED",
  payload: { message: "hola ponki" },
  result: null,
  result_sha256: null,
  required_capabilities: ["echo"],
  assigned_worker_id: null,
  attempts: 0,
  max_attempts: 3,
};

const ARTIFACTS: ArtifactListResponse = {
  items: [
    {
      id: "44444444-4444-4444-4444-444444444444",
      job_id: WAITING_JOB.id,
      name: "report.md",
      media_type: "text/markdown",
      size_bytes: 512,
      sha256: "b".repeat(64),
      created_at: NOW,
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", "X-Request-ID": "req-1" },
  });
}

function renderApp() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>,
  );
}

describe("PonkiOS API client", () => {
  it("parses structured API errors and attaches bearer auth", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        { error: { code: "UNAUTHORIZED", message: "Invalid admin token", request_id: "r42" } },
        401,
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const client = createApiClient("https://api.test/", "pka_secret");
    await expect(client.status()).rejects.toMatchObject({
      status: 401,
      code: "UNAUTHORIZED",
      message: "Invalid admin token",
      requestId: "r42",
    } satisfies Partial<ApiClientError>);

    expect(fetchMock).toHaveBeenCalledWith(
      "https://api.test/api/v1/status",
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer pka_secret" }),
      }),
    );
  });
});

describe("PonkiOS Dashboard", () => {
  let jobs: JobView[];
  let workers: WorkerListResponse;
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    jobs = [WAITING_JOB, QUEUED_JOB];
    workers = { items: [...WORKERS.items] };
    fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const headers = (init?.headers ?? {}) as Record<string, string>;

      if (headers.Authorization !== "Bearer pka_valid") {
        return jsonResponse(
          { error: { code: "UNAUTHORIZED", message: "Token inválido." } },
          401,
        );
      }
      if (url.endsWith("/api/v1/status")) {
        return jsonResponse(STATUS_OK);
      }
      if (url.endsWith("/api/v1/workers") && method === "GET") {
        return jsonResponse(workers);
      }
      if (url.endsWith("/api/v1/workers/register") && method === "POST") {
        const body = JSON.parse(String(init?.body)) as { name: string };
        const created: WorkerRegisterResponse = {
          worker: {
            id: "55555555-5555-5555-5555-555555555555",
            name: body.name,
            capabilities: ["echo", "agent_opencode"],
            enabled: true,
            online: false,
            last_heartbeat: null,
            created_at: NOW,
          },
          token: "pkw_once_only_token",
          token_expires_at: "2027-01-04T19:00:00Z",
        };
        workers = { items: [...workers.items, created.worker] };
        return jsonResponse(created, 201);
      }
      if (url.includes("/api/v1/jobs") && method === "GET" && url.endsWith("/artifacts")) {
        return jsonResponse(ARTIFACTS);
      }
      if (url.includes("/api/v1/jobs") && method === "GET") {
        return jsonResponse({ items: jobs, next_cursor: null } satisfies JobListResponse);
      }
      if (url.endsWith("/api/v1/jobs") && method === "POST") {
        const body = JSON.parse(String(init?.body)) as {
          type: JobView["type"];
          payload: Record<string, unknown>;
        };
        const created: JobView = {
          ...QUEUED_JOB,
          id: "66666666-6666-6666-6666-666666666666",
          type: body.type,
          payload: body.payload,
        };
        jobs = [created, ...jobs];
        return jsonResponse(created, 201);
      }
      if (url.endsWith("/approve") && method === "POST") {
        const body = JSON.parse(String(init?.body)) as { subject_sha256: string };
        expect(body.subject_sha256).toBe(DIGEST);
        const updated: JobView = { ...WAITING_JOB, status: "COMPLETED" };
        jobs = jobs.map((j) => (j.id === WAITING_JOB.id ? updated : j));
        return jsonResponse(updated);
      }
      if (url.endsWith("/cancel") && method === "POST") {
        const updated: JobView = { ...QUEUED_JOB, status: "CANCELLED" };
        jobs = jobs.map((j) => (j.id === QUEUED_JOB.id ? updated : j));
        return jsonResponse(updated);
      }
      return jsonResponse({ error: { code: "NOT_FOUND", message: "Not found" } }, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  async function login(user: ReturnType<typeof userEvent.setup>) {
    await user.clear(screen.getByLabelText("URL de la API"));
    await user.type(screen.getByLabelText("URL de la API"), "https://api.test");
    await user.type(screen.getByLabelText("Token de administrador"), "pka_valid");
    await user.click(screen.getByRole("button", { name: "Entrar al panel" }));
    await screen.findByText("Trabajos recientes");
  }

  it("rejects invalid token on login and connects with a valid admin token", async () => {
    const user = userEvent.setup();
    renderApp();

    await user.clear(screen.getByLabelText("URL de la API"));
    await user.type(screen.getByLabelText("URL de la API"), "https://api.test");
    await user.type(screen.getByLabelText("Token de administrador"), "pka_wrong");
    await user.click(screen.getByRole("button", { name: "Entrar al panel" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Token inválido.");

    await user.clear(screen.getByLabelText("Token de administrador"));
    await user.type(screen.getByLabelText("Token de administrador"), "pka_valid");
    await user.click(screen.getByRole("button", { name: "Entrar al panel" }));

    expect(await screen.findByText("mi-pc")).toBeInTheDocument();
    expect(screen.getByText("Conectada")).toBeInTheDocument();
    expect(window.sessionStorage.getItem("ponki.dashboard.session.v1")).toContain("pka_valid");
  });

  it("reviews artifacts and approves a waiting job bound to result_sha256", async () => {
    const user = userEvent.setup();
    renderApp();
    await login(user);

    await user.click(screen.getByRole("button", { name: /Aprobaciones/ }));
    expect(await screen.findByText("Resumen listo para revisar")).toBeInTheDocument();
    expect(await screen.findByText("report.md")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Nota de decisión (opcional)"), "Verificado");
    await user.click(screen.getByRole("button", { name: "Aprobar resultado" }));

    expect(await screen.findByRole("status")).toHaveTextContent("aprobado (COMPLETED)");
  });

  it("creates an echo job, enrolls a worker, shows honest local state, and signs out", async () => {
    const user = userEvent.setup();
    renderApp();
    await login(user);

    // Create echo job
    await user.click(screen.getByRole("button", { name: "Agentes y trabajos" }));
    await user.click(screen.getByRole("button", { name: "Nuevo trabajo" }));
    await user.type(screen.getByLabelText("Mensaje"), "ping desde dashboard");
    await user.click(screen.getByRole("button", { name: "Crear trabajo" }));
    expect(await screen.findByRole("status")).toHaveTextContent("encolado (Echo)");

    // Register worker and display one-time token
    await user.click(screen.getByRole("button", { name: "Workers" }));
    await user.click(screen.getByRole("button", { name: "Registrar worker" }));
    await user.type(screen.getByLabelText("Nombre"), "laptop-lab");
    await user.click(screen.getByRole("button", { name: "Emitir token" }));
    expect(await screen.findByText("pkw_once_only_token")).toBeInTheDocument();

    // Honest local academic section (no simulated data)
    await user.click(screen.getByRole("button", { name: /Cursos/ }));
    expect(screen.getByText("Cursos y calificaciones de UEDi")).toBeInTheDocument();
    expect(screen.getByText(/nunca muestra datos simulados/i)).toBeInTheDocument();

    // Sign out clears sessionStorage
    await user.click(screen.getByRole("button", { name: "Cerrar sesión" }));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Entrar al panel" })).toBeInTheDocument();
    });
    expect(window.sessionStorage.getItem("ponki.dashboard.session.v1")).toBeNull();
  });
});
