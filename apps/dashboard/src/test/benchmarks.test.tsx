import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { createApiClient } from "../api/client";
import type {
  BenchmarkResultsResponse,
  BenchmarkRunView,
  BenchmarkTargetView,
  WorkerView,
} from "../api/types";
import { BenchmarksView } from "../views/BenchmarksView";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("BenchmarksView", () => {
  it("registers a target, launches a benchmark, and supports deferred + manual grading", async () => {
    const now = "2026-12-06T20:00:00Z";
    const targets: BenchmarkTargetView[] = [
      {
        id: "t-1",
        slug: "moodle-lab",
        label: "Lab Moodle",
        base_url: "https://lab.example.edu",
        allowed_hosts: ["lab.example.edu"],
        auth_mode: "persistent_session",
        worker_id: "w-1",
        account_label: "Estudiante Lab",
        is_default: true,
        connection_status: "connected",
        status_detail: null,
        last_verified_at: now,
        enabled: true,
        notes: null,
        created_at: now,
        updated_at: now,
      },
    ];
    let currentRun: BenchmarkRunView = {
      id: "11111111-1111-4111-8111-111111111111",
      job_id: "22222222-2222-4222-8222-222222222222",
      target_id: "t-1",
      target_slug: "moodle-lab",
      quiz_id: "42",
      mode: "mcp",
      engine: "persistent_browser",
      provider: "openai",
      model: "gpt-4o-mini",
      config: {},
      execution_status: "completed",
      evaluation_status: "unavailable",
      progress: {
        current_question: 1,
        total_questions: 1,
        answered: 1,
        skipped: 0,
        timeouts: 0,
        errors: 0,
        remaining_ms: null,
        phase: "completed",
        updated_at: now,
      },
      metrics: {
        init_ms: 100,
        auth_ms: 50,
        exam_total_ms: 500,
        avg_extraction_ms: 15,
        avg_download_ms: 0,
        avg_processing_ms: 0,
        avg_serialization_ms: 2,
        avg_inference_ms: 120,
        avg_submission_ms: 10,
        avg_total_ms: 150,
        p50_ms: 150,
        p95_ms: 150,
        p99_ms: 150,
        total_questions: 1,
        answered: 1,
        skipped: 0,
        timeouts: 0,
        invalid: 0,
        errors: 0,
        unsupported: 0,
        graded_questions: 0,
        pending_grading_questions: 1,
        correct: 0,
        incorrect: 0,
        partial: 0,
        accuracy: null,
        total_score: null,
        max_score: null,
        score_pct: null,
        textual: {
          total: 1,
          answered: 1,
          graded: 0,
          pending_grading: 1,
          correct: 0,
          incorrect: 0,
          partial: 0,
          skipped: 0,
          timeouts: 0,
          invalid: 0,
          errors: 0,
          unsupported: 0,
          accuracy: null,
          score: null,
          max_score: null,
          avg_inference_ms: 120,
          avg_total_ms: 150,
        },
        visual: {
          total: 0,
          answered: 0,
          graded: 0,
          pending_grading: 0,
          correct: 0,
          incorrect: 0,
          partial: 0,
          skipped: 0,
          timeouts: 0,
          invalid: 0,
          errors: 0,
          unsupported: 0,
          accuracy: null,
          score: null,
          max_score: null,
          avg_inference_ms: null,
          avg_total_ms: null,
        },
        input_tokens: 40,
        output_tokens: 8,
        image_tokens: null,
        estimated_cost_usd: null,
        cost_source: null,
        mcp_calls: 3,
        image_count: 0,
        image_bytes: 0,
        cache_hits: 0,
        cache_misses: 0,
        provider: "openai",
        model: "gpt-4o-mini",
        mode: "mcp",
        engine: "persistent_browser",
        agent_version: null,
        connector_version: null,
      },
      error_message: null,
      started_at: now,
      finished_at: now,
      graded_at: null,
      created_at: now,
      updated_at: now,
    };

    let currentResults: BenchmarkResultsResponse = {
      run: currentRun,
      attempts: [],
      questions: [
        {
          question_id: "att1:q1",
          question_key: "qk_12345678",
          question_index: 0,
          question_type: "single_choice",
          content: [{ type: "text", value: "¿Cuánto es 2 + 2?" }],
          options: [
            { id: 0, option_key: "ok_1", content: [{ type: "text", value: "4" }] },
          ],
          has_images: false,
          remaining_ms: 10000,
          metadata: {},
        },
      ],
      results: [
        {
          id: "res-1",
          run_id: currentRun.id,
          attempt_id: null,
          question_id: "att1:q1",
          question_key: "qk_12345678",
          question_index: 0,
          question_type: "single_choice",
          is_visual: false,
          provider: "openai",
          model: "gpt-4o-mini",
          question: {
            question_id: "att1:q1",
            question_key: "qk_12345678",
            question_index: 0,
            question_type: "single_choice",
            content: [{ type: "text", value: "¿Cuánto es 2 + 2?" }],
            options: [
              { id: 0, option_key: "ok_1", content: [{ type: "text", value: "4" }] },
            ],
            has_images: false,
            remaining_ms: 10000,
            metadata: {},
          },
          raw_response: '{"selected":[0]}',
          selected: [0],
          selected_option_keys: ["ok_1"],
          answer_text: null,
          answer_fields: {},
          extraction_ms: 15,
          download_ms: 0,
          processing_ms: 0,
          serialization_ms: 2,
          inference_ms: 120,
          submission_ms: 10,
          total_ms: 150,
          status: "answered",
          error_code: null,
          error_message: null,
          input_tokens: 40,
          output_tokens: 8,
          image_tokens: null,
          estimated_cost_usd: null,
          cost_source: null,
          mcp_calls: 3,
          image_count: 0,
          image_bytes: 0,
          cache_hits: 0,
          cache_misses: 0,
          correct: null,
          score: null,
          max_score: null,
          correct_answer: null,
          grading_source: null,
          grading_note: null,
          graded_at: null,
        },
      ],
    };

    const gradeSpy = vi.fn();
    const syncSpy = vi.fn();
    const resolveSpy = vi.fn();
    const createSpy = vi.fn();
    const defaultsSpy = vi.fn();

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method ?? "GET";
        if (url.endsWith("/api/v1/benchmarks/targets") && method === "GET") {
          return jsonResponse({ items: targets });
        }
        if (url.endsWith("/api/v1/benchmarks/defaults") && method === "GET") {
          return jsonResponse({
            default_target: "moodle-lab",
            mode: "mcp",
            engine: "persistent_browser",
            provider: "openai",
            model: "gpt-4o-mini",
            execution: {
              question_timeout_ms: 15000,
              exam_timeout_ms: 600000,
              response_mode: "immediate",
              context_mode: "independent",
              concurrency: 1,
              timeout_policy: "skip",
            },
            multimodal: {
              enabled: true,
              mode: "native",
              preserve_original: true,
              cache_enabled: true,
              ocr_enabled: false,
              screenshot_fallback: true,
            },
          });
        }
        if (url.endsWith("/api/v1/benchmarks/defaults") && method === "PUT") {
          const body = JSON.parse(String(init?.body ?? "{}"));
          defaultsSpy(body);
          return jsonResponse(body);
        }
        if (url.endsWith("/api/v1/benchmarks/resolve-url") && method === "POST") {
          const body = JSON.parse(String(init?.body ?? "{}")) as { url: string };
          resolveSpy(body.url);
          return jsonResponse({
            parsed: {
              normalized_url: body.url,
              scheme: "https",
              host: "lab.example.edu",
              port: null,
              base_path: "",
              page_kind: "view",
              quiz_id: "42",
              quiz_id_param: "id",
              attempt_id: null,
              page: null,
            },
            registered: true,
            target: targets[0],
            matching_targets: [targets[0]],
            requires_account_selection: false,
            recommended_action: "run",
            existing_run_id: null,
            message: "Enlace de cuestionario 42 reconocido en 'moodle-lab'.",
          });
        }
        if (url.endsWith("/api/v1/benchmarks") && method === "POST") {
          const body = JSON.parse(String(init?.body ?? "{}"));
          createSpy(body);
          return jsonResponse(currentRun, 201);
        }
        if (url.endsWith("/api/v1/benchmarks") && method === "GET") {
          return jsonResponse({ items: [currentRun] });
        }
        if (url.endsWith("/api/v1/benchmarks/compare") && method === "GET") {
          return jsonResponse({
            items: [
              {
                run_id: currentRun.id,
                target_slug: currentRun.target_slug,
                quiz_id: currentRun.quiz_id,
                mode: currentRun.mode,
                provider: currentRun.provider,
                model: currentRun.model,
                execution_status: currentRun.execution_status,
                evaluation_status: currentRun.evaluation_status,
                accuracy: currentRun.metrics.accuracy,
                score_pct: currentRun.metrics.score_pct,
                total_score: currentRun.metrics.total_score,
                max_score: currentRun.metrics.max_score,
                avg_inference_ms: currentRun.metrics.avg_inference_ms,
                p50_ms: currentRun.metrics.p50_ms,
                p95_ms: currentRun.metrics.p95_ms,
                textual_accuracy: currentRun.metrics.textual.accuracy,
                visual_accuracy: currentRun.metrics.visual.accuracy,
                input_tokens: currentRun.metrics.input_tokens,
                output_tokens: currentRun.metrics.output_tokens,
                estimated_cost_usd: null,
                created_at: now,
              },
            ],
          });
        }
        if (url.includes("/results") && method === "GET") {
          return jsonResponse(currentResults);
        }
        if (url.includes("/grade") && method === "POST") {
          gradeSpy(JSON.parse(String(init?.body ?? "{}")));
          currentRun = {
            ...currentRun,
            evaluation_status: "graded",
            metrics: {
              ...currentRun.metrics,
              graded_questions: 1,
              pending_grading_questions: 0,
              correct: 1,
              accuracy: 1.0,
              total_score: 1.0,
              max_score: 1.0,
              score_pct: 1.0,
            },
          };
          currentResults = {
            ...currentResults,
            run: currentRun,
            results: [{ ...currentResults.results[0], correct: true, score: 1, max_score: 1 }],
          };
          return jsonResponse(currentResults);
        }
        if (url.includes("/sync-grades") && method === "POST") {
          syncSpy();
          return jsonResponse(
            { run_id: currentRun.id, job_id: "33333333-3333-4333-8333-333333333333", status: "QUEUED" },
            202,
          );
        }
        return jsonResponse({}, 404);
      }),
    );

    const workers: WorkerView[] = [
      {
        id: "w-1",
        name: "mi-pc",
        capabilities: ["echo", "benchmark_moodle"],
        enabled: true,
        online: true,
        last_heartbeat: now,
        created_at: now,
      },
    ];

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <BenchmarksView client={createApiClient("https://api.test", "pka_test")} workers={workers} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/1 en línea \/ 1 registrados/i)).toBeInTheDocument();
    expect(await screen.findByText("¿Cuánto es 2 + 2?")).toBeInTheDocument();
    expect(screen.getByText("pendiente de calificación")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "✓ Correcta" }));
    await waitFor(() => expect(gradeSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Calificación manual guardada/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sincronizar notas Moodle" }));
    await waitFor(() => expect(syncSpy).toHaveBeenCalledTimes(1));

    // Verify Moodle link resolution, launch directly from URL, and save user defaults
    const urlInput = screen.getByLabelText("Enlace Moodle");
    await user.type(urlInput, "https://lab.example.edu/mod/quiz/view.php?id=42");
    await user.click(screen.getByRole("button", { name: "Verificar enlace" }));
    await waitFor(() => expect(resolveSpy).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/moodle-lab \(connected\) · view · quiz=42/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Guardar predeterminados" }));
    await waitFor(() => expect(defaultsSpy).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole("button", { name: "Iniciar benchmark" }));
    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(1));
    expect(createSpy.mock.calls[0][0].moodle_url).toBe(
      "https://lab.example.edu/mod/quiz/view.php?id=42",
    );
  });
});
