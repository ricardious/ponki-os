import { ApiClientError, normalizeBaseUrl } from "./client";

export interface LocalHealthResponse {
  status: "ok";
  version: string;
  server_time: string;
  snapshot_taken_at: string | null;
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
  agents: Record<string, { ready: boolean; problem: string | null }>;
}

export interface LocalBridgeClient {
  readonly baseUrl: string;
  health(): Promise<LocalHealthResponse>;
  courses(): Promise<LocalCoursesResponse>;
  tasks(): Promise<LocalTasksResponse>;
  calendar(): Promise<LocalCalendarResponse>;
  knowledge(): Promise<LocalKnowledgeResponse>;
  integrations(): Promise<LocalIntegrationsResponse>;
}

export function createLocalBridgeClient(baseUrl: string, token: string): LocalBridgeClient {
  const root = normalizeBaseUrl(baseUrl);

  async function get<T>(path: string): Promise<T> {
    let response: Response;
    try {
      response = await fetch(`${root}${path}`, {
        method: "GET",
        headers: {
          Accept: "application/json",
          Authorization: `Bearer ${token}`,
        },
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
    health: () => get<LocalHealthResponse>("/local/health"),
    courses: () => get<LocalCoursesResponse>("/local/courses"),
    tasks: () => get<LocalTasksResponse>("/local/tasks"),
    calendar: () => get<LocalCalendarResponse>("/local/calendar"),
    knowledge: () => get<LocalKnowledgeResponse>("/local/knowledge"),
    integrations: () => get<LocalIntegrationsResponse>("/local/integrations"),
  };
}
