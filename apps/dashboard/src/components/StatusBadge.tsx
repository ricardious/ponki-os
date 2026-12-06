import type { JobStatus } from "../api/types";
import { JOB_STATUS_META } from "../lib/format";

export function StatusBadge({ status }: { status: JobStatus }) {
  const meta = JOB_STATUS_META[status];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap font-mono text-[11.5px] lowercase ${meta.badge}`}>
      <span
        className={`h-1.5 w-1.5 rounded-full ${meta.dot} ${meta.live ? "animate-pulse-live" : ""}`}
        aria-hidden="true"
      />
      {meta.label}
    </span>
  );
}
