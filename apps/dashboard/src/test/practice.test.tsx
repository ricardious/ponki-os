import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type {
  LocalBridgeClient,
  LocalPracticeListResponse,
  LocalPracticeWorksheet,
} from "../api/local";
import { PracticeView } from "../views/PracticeView";

const LIST_DATA: LocalPracticeListResponse = {
  pending_count: 1,
  in_progress_count: 0,
  completed_count: 0,
  nightly_reminder_hour: 20,
  items: [
    {
      run_id: "run-practice-01",
      quiz_id: "42",
      target_slug: "moodle-lab",
      provider: "openai",
      model: "gpt-4o-mini",
      evaluation_status: "graded",
      created_at: "2026-12-12T18:00:00+00:00",
      question_count: 2,
      has_images: true,
      status: "pending",
      draft_answered_count: 0,
      attempts_count: 0,
      best_correct: null,
      best_gradable: null,
      best_accuracy: null,
      last_completed_at: null,
    },
  ],
};

const WORKSHEET: LocalPracticeWorksheet = {
  run_id: "run-practice-01",
  quiz_id: "42",
  target_slug: "moodle-lab",
  evaluation_status: "graded",
  created_at: "2026-12-12T18:00:00+00:00",
  status: "pending",
  question_count: 2,
  questions: [
    {
      question_id: "q1",
      question_index: 0,
      question_type: "single_choice",
      has_images: true,
      content: [
        {
          type: "text",
          value: "¿Qué evita la paginación?",
          mime_type: null,
          asset_id: null,
          width: null,
          height: null,
        },
        {
          type: "image",
          value: "",
          mime_type: "image/png",
          asset_id: "asset_1",
          width: 100,
          height: 100,
          image_data_uri: "data:image/png;base64,AAAA",
        },
      ],
      options: [
        {
          id: 0,
          option_key: "opt_a",
          content: [
            {
              type: "text",
              value: "Fragmentación interna",
              mime_type: null,
              asset_id: null,
              width: null,
              height: null,
            },
          ],
        },
        {
          id: 1,
          option_key: "opt_b",
          content: [
            {
              type: "text",
              value: "Fragmentación externa",
              mime_type: null,
              asset_id: null,
              width: null,
              height: null,
            },
          ],
        },
      ],
      matching_prompts: [],
      matching_choices: [],
    },
    {
      question_id: "q2",
      question_index: 1,
      question_type: "text",
      has_images: false,
      content: [
        {
          type: "text",
          value: "Define TLB con tus propias palabras.",
          mime_type: null,
          asset_id: null,
          width: null,
          height: null,
        },
      ],
      options: [],
      matching_prompts: [],
      matching_choices: [],
    },
  ],
  draft_answers: {},
  draft_updated_at: null,
  attempts: [],
};

function makeBridge(): LocalBridgeClient {
  const submitAttempt = {
    attempt_id: "att-1",
    submitted_at: "2026-12-12T20:10:00+00:00",
    source: "web" as const,
    total_questions: 2,
    answered_count: 2,
    correct_count: 1,
    incorrect_count: 0,
    self_review_count: 1,
    unanswered_count: 0,
    gradable_count: 1,
    accuracy: 1,
    obsidian_note_path: "/vault/Universidad/Prácticas/nota.md",
    items: [
      {
        question_id: "q1",
        question_index: 0,
        question_type: "single_choice",
        user_answer: { selected: [1], answer_text: null, answer_fields: {} },
        reference_selected: [1],
        reference_text: null,
        reference_fields: {},
        reference_source: "official_correct" as const,
        grading_note: null,
        verdict: "correct" as const,
        user_display: "2. Fragmentación externa",
        reference_display: "2. Fragmentación externa",
      },
      {
        question_id: "q2",
        question_index: 1,
        question_type: "text",
        user_answer: { selected: [], answer_text: "Caché de traducciones", answer_fields: {} },
        reference_selected: [],
        reference_text: "Buffer de traducción de direcciones",
        reference_fields: {},
        reference_source: "official_wrong_ai" as const,
        grading_note: "Revisar capítulo 8.",
        verdict: "self_review" as const,
        user_display: "Caché de traducciones",
        reference_display: "Buffer de traducción de direcciones",
      },
    ],
  };

  return {
    baseUrl: "http://127.0.0.1:8766",
    health: vi.fn(),
    courses: vi.fn(),
    tasks: vi.fn(),
    calendar: vi.fn(),
    knowledge: vi.fn(),
    integrations: vi.fn(),
    practiceList: vi.fn().mockResolvedValue(LIST_DATA),
    practiceGet: vi.fn().mockResolvedValue(WORKSHEET),
    practiceSaveDraft: vi.fn().mockResolvedValue({
      run_id: "run-practice-01",
      draft_answered_count: 1,
      draft_updated_at: "2026-12-12T20:05:00+00:00",
    }),
    practiceSubmit: vi.fn().mockResolvedValue({
      attempt: submitAttempt,
      worksheet: { ...WORKSHEET, status: "completed", attempts: [submitAttempt] },
    }),
    practiceReset: vi.fn().mockResolvedValue({ run_id: "run-practice-01", reset: true }),
  };
}

describe("PracticeView", () => {
  it("opens an answer-hidden worksheet, warns on partial submit, and reveals graded review", async () => {
    const user = userEvent.setup();
    const bridge = makeBridge();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <PracticeView bridge={bridge} data={LIST_DATA} />
      </QueryClientProvider>,
    );

    expect(screen.getByText("Quiz 42")).toBeInTheDocument();
    expect(screen.getByText("PENDIENTE")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Practicar" }));

    await waitFor(() => {
      expect(screen.getByText("¿Qué evita la paginación?")).toBeInTheDocument();
    });
    expect(screen.getByAltText("Imagen de pregunta 2")).toHaveAttribute(
      "src",
      "data:image/png;base64,AAAA",
    );
    expect(screen.queryByText("Clave confirmada")).not.toBeInTheDocument();

    // Answer only Q1 and save partial progress
    await user.click(screen.getByLabelText("Fragmentación externa"));
    await user.click(screen.getByRole("button", { name: /Guardar progreso/i }));
    await waitFor(() => {
      expect(bridge.practiceSaveDraft).toHaveBeenCalledTimes(1);
    });

    // Clicking submit with 1 missing shows non-blocking confirmation
    await user.click(screen.getByRole("button", { name: /Terminar y calificar/i }));
    expect(screen.getByText(/sin responder/i)).toBeInTheDocument();

    // Fill Q2 and submit cleanly
    await user.type(
      screen.getByPlaceholderText("Escribe tu respuesta aquí..."),
      "Caché de traducciones",
    );
    await user.click(screen.getByRole("button", { name: /Terminar y calificar/i }));

    await waitFor(() => {
      expect(screen.getByText("Clave confirmada")).toBeInTheDocument();
    });
    expect(screen.getByText("1/1")).toBeInTheDocument();
    expect(screen.getByText(/La IA falló esta pregunta en Moodle/i)).toBeInTheDocument();
    expect(screen.getByText(/guardada también en Obsidian/i)).toBeInTheDocument();
  });
});
