import type { JobStatus, JobType } from "../api/types";

export const JOB_STATUS_META: Record<
  JobStatus,
  { label: string; badge: string; dot: string }
> = {
  QUEUED: {
    label: "En cola",
    badge: "border-[#38BDF8]/30 bg-[#38BDF8]/10 text-[#7DD3FC]",
    dot: "bg-[#38BDF8]",
  },
  RUNNING: {
    label: "En curso",
    badge: "border-[#8B5CF6]/40 bg-[#8B5CF6]/15 text-[#C4B5FD]",
    dot: "bg-[#8B5CF6]",
  },
  WAITING_APPROVAL: {
    label: "Esperando aprobación",
    badge: "border-amber-400/35 bg-amber-400/10 text-amber-300",
    dot: "bg-amber-400",
  },
  COMPLETED: {
    label: "Completado",
    badge: "border-emerald-400/30 bg-emerald-400/10 text-emerald-300",
    dot: "bg-emerald-400",
  },
  REJECTED: {
    label: "Rechazado",
    badge: "border-rose-400/30 bg-rose-400/10 text-rose-300",
    dot: "bg-rose-400",
  },
  FAILED: {
    label: "Fallido",
    badge: "border-rose-400/35 bg-rose-500/15 text-rose-300",
    dot: "bg-rose-500",
  },
  CANCELLED: {
    label: "Cancelado",
    badge: "border-slate-500/35 bg-slate-500/10 text-slate-300",
    dot: "bg-slate-400",
  },
};

export const JOB_TYPE_LABEL: Record<JobType, string> = {
  echo: "Echo",
  agent_codex: "Codex",
  agent_opencode: "OpenCode",
};

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "Sin registro";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return new Intl.DateTimeFormat("es-GT", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(parsed);
}

export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return "Nunca";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  const seconds = Math.round((parsed.getTime() - Date.now()) / 1000);
  const abs = Math.abs(seconds);
  const rtf = new Intl.RelativeTimeFormat("es", { numeric: "auto" });
  if (abs < 60) return rtf.format(seconds, "second");
  const minutes = Math.round(seconds / 60);
  if (Math.abs(minutes) < 60) return rtf.format(minutes, "minute");
  const hours = Math.round(minutes / 60);
  if (Math.abs(hours) < 24) return rtf.format(hours, "hour");
  return rtf.format(Math.round(hours / 24), "day");
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

export function shortId(id: string): string {
  return id.slice(0, 8);
}

export function jobPreview(job: { type: JobType; payload: Record<string, unknown> }): string {
  if (job.type === "echo" && typeof job.payload.message === "string") {
    return job.payload.message;
  }
  if (typeof job.payload.prompt === "string") {
    return job.payload.prompt;
  }
  return JSON.stringify(job.payload);
}
