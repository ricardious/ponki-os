import { ApiClientError, normalizeBaseUrl } from "./client";

export interface LocalHealthResponse {
  status: "ok";
  version: string;
  server_time: string;
  snapshot_taken_at: string | null;
  pending_practices?: number;
}

export interface LocalGrade {
  id: number;
  name: string;
  grade: string;
  maximum: number | null;
  feedback: string;
}

export interface LocalCourseItem {
  id: number;
  name: string;
  folder: string;
  prefix: string;
  assignments_total: number;
  assignments_pending: number;
  materials_count: number;
  grades: LocalGrade[];
  knowledge: {
    concepts_total: number;
    concepts_reviewed: number;
    concepts_unverified: number;
    concepts_unpracticed: number;
    proposals: number;
    sources: number;
  };
  next_exam: {
    title: string;
    when: string;
    source: string;
    timed: boolean;
  } | null;
}

export interface LocalCoursesResponse {
  snapshot_taken_at: string | null;
  courses: LocalCourseItem[];
}

export interface LocalTaskItem {
  id: string;
  assignment_id: number | null;
  course_id: number | null;
  course: string;
  title: string;
  kind: string;
  source: "UEDi" | "Clase";
  status: string;
  due: string | null;
  timed: boolean;
  overdue: boolean;
  quote: string | null;
}

export interface LocalTasksResponse {
  snapshot_taken_at: string | null;
  tasks: LocalTaskItem[];
  deduplicated_notices: {
    number: number;
    course: string;
    what: string;
    matched_uedi: string;
  }[];
}

export interface LocalCalendarEvent {
  id: string;
  when: string;
  timed: boolean;
  course: string;
  title: string;
  kind: string;
  source: "UEDi" | "Clase";
  is_exam: boolean;
}

export interface LocalCalendarResponse {
  snapshot_taken_at: string | null;
  events: LocalCalendarEvent[];
  weekly_plan: {
    start: string;
    end: string;
    is_empty: boolean;
    text: string;
    schedule: { day: string; items: string[] }[];
    courses: {
      course: string;
      next_exam: { title: string; when: string } | null;
      upcoming_count: number;
    }[];
  };
}

export interface LocalKnowledgeCourse {
  course_id: number;
  course_name: string;
  prefix: string;
  map_name: string;
  available_maps: string[];
  concepts: {
    title: string;
    name: string;
    estado: string;
    verificacion: string;
    requires: string[];
    part_of: string[];
    sources: string[];
    owner_note: boolean;
  }[];
  sources: {
    title: string;
    archivo: string;
    kind: "pdf" | "clase";
    detail: string;
    estado: string;
  }[];
  gaps: {
    needs_attention: boolean;
    unverified_concepts: string[];
    draft_concepts: string[];
    reviewed_concepts: string[];
    unpracticed_concepts: string[];
    missing_prerequisites: { name: string; required_by: string[] }[];
    proposals: { title: string; target: string }[];
    exercises_count: number;
    questions_count: number;
  };
}

export interface LocalKnowledgeResponse {
  vault: string;
  courses: LocalKnowledgeCourse[];
}

export interface LocalIntegrationsResponse {
  uedi: {
    configured: boolean;
    snapshot_taken_at: string | null;
    courses_count: number;
    warnings_count: number;
  };
  telegram: {
    configured: boolean;
    error: string | null;
  };
  drive_classes: {
    rclone_configured: boolean;
    saved_transcripts: number;
    announced_dates: number;
  };
  obsidian: {
    vault_path: string;
    vault_exists: boolean;
  };
  agents: Record<string, {
    ready: boolean;
    problem: string | null;
    primary?: boolean;
    model?: string | null;
    variant?: string | null;
  }>;
}

export interface LocalPracticeAnswer {
  selected: number[];
  answer_text: string | null;
  answer_fields: Record<string, string>;
}

export interface LocalPracticeListItem {
  run_id: string;
  quiz_id: string;
  target_slug: string;
  provider: string;
  model: string;
  evaluation_status: string;
  created_at: string;
  question_count: number;
  has_images: boolean;
  status: "pending" | "in_progress" | "completed";
  draft_answered_count: number;
  attempts_count: number;
  best_correct: number | null;
  best_gradable: number | null;
  best_accuracy: number | null;
  last_completed_at: string | null;
}

export interface LocalPracticeListResponse {
  pending_count: number;
  in_progress_count: number;
  completed_count: number;
  nightly_reminder_hour: number;
  items: LocalPracticeListItem[];
}

export interface LocalPracticeBlock {
  type: "text" | "image" | "latex" | "table";
  value: string;
  mime_type: string | null;
  asset_id: string | null;
  width: number | null;
  height: number | null;
  image_data_uri?: string | null;
}

export interface LocalPracticeOption {
  id: number;
  option_key: string;
  content: LocalPracticeBlock[];
}

export interface LocalPracticeQuestion {
  question_id: string;
  question_index: number;
  question_type: string;
  has_images: boolean;
  content: LocalPracticeBlock[];
  options: LocalPracticeOption[];
  matching_prompts: string[];
  matching_choices: string[];
}

export interface LocalPracticeFeedback {
  question_id: string;
  question_index: number;
  question_type: string;
  user_answer: LocalPracticeAnswer;
  reference_selected: number[];
  reference_text: string | null;
  reference_fields: Record<string, string>;
  reference_source: "official_correct" | "official_wrong_ai" | "ai_pending" | "none";
  grading_note: string | null;
  verdict: "correct" | "incorrect" | "self_review" | "unanswered" | "no_reference";
  user_display: string;
  reference_display: string;
}

export interface LocalPracticeAttempt {
  attempt_id: string;
  submitted_at: string;
  source: "web" | "telegram" | "cli";
  total_questions: number;
  answered_count: number;
  correct_count: number;
  incorrect_count: number;
  self_review_count: number;
  unanswered_count: number;
  gradable_count: number;
  accuracy: number | null;
  obsidian_note_path: string | null;
  items: LocalPracticeFeedback[];
}

export interface LocalPracticeWorksheet {
  run_id: string;
  quiz_id: string;
  target_slug: string;
  evaluation_status: string;
  created_at: string;
  status: "pending" | "in_progress" | "completed";
  question_count: number;
  questions: LocalPracticeQuestion[];
  draft_answers: Record<string, LocalPracticeAnswer>;
  draft_updated_at: string | null;
  attempts: LocalPracticeAttempt[];
}

export interface LocalPracticeSubmitResponse {
  attempt: LocalPracticeAttempt;
  worksheet: LocalPracticeWorksheet;
}

export interface LocalBridgeClient {
  readonly baseUrl: string;
  health(): Promise<LocalHealthResponse>;
  courses(): Promise<LocalCoursesResponse>;
  tasks(): Promise<LocalTasksResponse>;
  calendar(): Promise<LocalCalendarResponse>;
  knowledge(): Promise<LocalKnowledgeResponse>;
  integrations(): Promise<LocalIntegrationsResponse>;
  practiceList(): Promise<LocalPracticeListResponse>;
  practiceGet(runId: string): Promise<LocalPracticeWorksheet>;
  practiceSaveDraft(
    runId: string,
    answers: Record<string, LocalPracticeAnswer>,
  ): Promise<{ run_id: string; draft_answered_count: number; draft_updated_at: string }>;
  practiceSubmit(
    runId: string,
    answers: Record<string, LocalPracticeAnswer>,
  ): Promise<LocalPracticeSubmitResponse>;
  practiceReset(runId: string): Promise<{ run_id: string; reset: boolean }>;
}

/** Trade the one-use secret of `ponki dashboard open` for the bridge token. */
export async function pairLocalBridge(baseUrl: string, secret: string): Promise<string> {
  const response = await fetch(`${normalizeBaseUrl(baseUrl)}/local/pair`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secret }),
  });
  const body = (await response.json()) as { token?: unknown };
  if (!response.ok || typeof body.token !== "string") {
    throw new ApiClientError(response.status, "BRIDGE_PAIR", "No se pudo enlazar el puente local.");
  }
  return body.token;
}

export function createLocalBridgeClient(baseUrl: string, token: string): LocalBridgeClient {
  const root = normalizeBaseUrl(baseUrl);

  async function request<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
    let response: Response;
    const headers: Record<string, string> = {
      Accept: "application/json",
      Authorization: `Bearer ${token}`,
    };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    try {
      response = await fetch(`${root}${path}`, {
        method,
        headers,
        body: body !== undefined ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiClientError(
        0,
        "BRIDGE_UNREACHABLE",
        "No se pudo conectar al puente local. Ejecuta `uv run ponki dashboard serve` en tu PC.",
      );
    }

    if (!response.ok) {
      const msg =
        response.status === 401
          ? "Token del puente local inválido. Ejecuta `uv run ponki dashboard token`."
          : response.status === 403
            ? "Origen bloqueado por el puente local. Añade este dominio con `--origin`."
            : `Error del puente local (HTTP ${response.status}).`;
      throw new ApiClientError(response.status, `BRIDGE_${response.status}`, msg);
    }

    return (await response.json()) as T;
  }

  return {
    baseUrl: root,
    health: () => request<LocalHealthResponse>("GET", "/local/health"),
    courses: () => request<LocalCoursesResponse>("GET", "/local/courses"),
    tasks: () => request<LocalTasksResponse>("GET", "/local/tasks"),
    calendar: () => request<LocalCalendarResponse>("GET", "/local/calendar"),
    knowledge: () => request<LocalKnowledgeResponse>("GET", "/local/knowledge"),
    integrations: () => request<LocalIntegrationsResponse>("GET", "/local/integrations"),
    practiceList: () => request<LocalPracticeListResponse>("GET", "/local/practice"),
    practiceGet: (runId) =>
      request<LocalPracticeWorksheet>("GET", `/local/practice/${encodeURIComponent(runId)}`),
    practiceSaveDraft: (runId, answers) =>
      request("POST", `/local/practice/${encodeURIComponent(runId)}/draft`, { answers }),
    practiceSubmit: (runId, answers) =>
      request<LocalPracticeSubmitResponse>(
        "POST",
        `/local/practice/${encodeURIComponent(runId)}/submit`,
        { answers },
      ),
    practiceReset: (runId) =>
      request("POST", `/local/practice/${encodeURIComponent(runId)}/reset`, {}),
  };
}
