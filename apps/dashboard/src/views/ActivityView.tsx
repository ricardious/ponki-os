import type { JobView } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { JOB_TYPE_LABEL, formatDateTime, jobPreview } from "../lib/format";

export function ActivityView({ jobs }: { jobs: JobView[] }) {
  const sorted = [...jobs].sort(
    (a, b) => new Date(b.updated_at).getTime() - new Date(a.updated_at).getTime(),
  );

  if (sorted.length === 0) {
    return (
      <div className="rounded-xl border border-[#232744] bg-[#0F1121] p-8 text-sm text-slate-400">
        No hay actividad registrada todavía.
      </div>
    );
  }

  return (
    <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
      <div className="border-b border-[#232744] px-5 py-3.5">
        <h2 className="text-sm font-semibold text-white">
          Historial reciente ({sorted.length})
        </h2>
      </div>
      <ol className="divide-y divide-[#232744]">
        {sorted.map((job) => (
          <li key={job.id} className="flex flex-wrap items-start justify-between gap-4 px-5 py-3.5">
            <div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge status={job.status} />
                <span className="text-xs font-medium text-[#C4B5FD]">
                  {JOB_TYPE_LABEL[job.type]}
                </span>
                <span className="font-mono text-xs text-slate-500">{job.id.slice(0, 8)}</span>
              </div>
              <p className="text-sm text-slate-200">{jobPreview(job)}</p>
              {job.error && (
                <p className="font-mono text-xs text-rose-300">
                  {job.error.code}: {job.error.message}
                </p>
              )}
            </div>
            <div className="text-right text-xs text-slate-400">
              <p>{formatDateTime(job.updated_at)}</p>
              <p className="text-slate-500">
                Intento {job.attempts}/{job.max_attempts}
              </p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}
