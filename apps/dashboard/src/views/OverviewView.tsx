import { AlertTriangle, CheckCircle2, Cpu, Terminal } from "lucide-react";

import type { JobView, StatusResponse, WorkerView } from "../api/types";
import type { NavSection } from "../components/Shell";
import { StatusBadge } from "../components/StatusBadge";
import { JOB_TYPE_LABEL, formatDateTime, formatRelative, jobPreview } from "../lib/format";

interface OverviewViewProps {
  status: StatusResponse | undefined;
  workers: WorkerView[];
  jobs: JobView[];
  loading: boolean;
  error: string | null;
  onNavigate: (section: NavSection) => void;
}

export function OverviewView({
  status,
  workers,
  jobs,
  loading,
  error,
  onNavigate,
}: OverviewViewProps) {
  if (error) {
    return (
      <div
        role="alert"
        className="rounded-xl border border-rose-500/35 bg-rose-500/10 p-5 text-sm text-rose-200"
      >
        {error}
      </div>
    );
  }

  const waiting = jobs.filter((job) => job.status === "WAITING_APPROVAL");
  const running = status?.jobs_by_status.RUNNING ?? 0;
  const queued = status?.jobs_by_status.QUEUED ?? 0;
  const waitingCount = status?.jobs_by_status.WAITING_APPROVAL ?? waiting.length;
  const onlineWorkers = status?.workers_online ?? workers.filter((w) => w.online).length;

  return (
    <div className="space-y-8">
      <section className="grid gap-4 border-b border-[#232744] pb-6 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[#232744] bg-[#0F1121] p-4">
          <p className="text-xs text-slate-400">Base de datos</p>
          <p className="mt-2 font-display text-2xl font-semibold text-white">
            {loading ? "..." : status?.database === "ok" ? "Conectada" : "No disponible"}
          </p>
          <p className="mt-1 font-mono text-xs text-slate-400">
            {status ? `API ${status.api_version} / contratos ${status.contracts_version}` : "—"}
          </p>
        </div>

        <button
          type="button"
          onClick={() => onNavigate("workers")}
          className="rounded-xl border border-[#232744] bg-[#0F1121] p-4 text-left transition-colors hover:border-[#38BDF8]/50"
        >
          <p className="text-xs text-slate-400">Workers en línea</p>
          <p className="mt-2 font-display text-2xl font-semibold text-[#38BDF8]">
            {loading ? "..." : `${onlineWorkers} / ${workers.length}`}
          </p>
          <p className="mt-1 text-xs text-slate-400">Derivado del último heartbeat</p>
        </button>

        <button
          type="button"
          onClick={() => onNavigate("agents")}
          className="rounded-xl border border-[#232744] bg-[#0F1121] p-4 text-left transition-colors hover:border-[#8B5CF6]/50"
        >
          <p className="text-xs text-slate-400">Cola activa</p>
          <p className="mt-2 font-display text-2xl font-semibold text-[#C4B5FD]">
            {loading ? "..." : running + queued}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            {running} en curso, {queued} en cola
          </p>
        </button>

        <button
          type="button"
          onClick={() => onNavigate("approvals")}
          className="rounded-xl border border-[#232744] bg-[#0F1121] p-4 text-left transition-colors hover:border-amber-400/50"
        >
          <p className="text-xs text-slate-400">Por aprobar</p>
          <p
            className={`mt-2 font-display text-2xl font-semibold ${
              waitingCount > 0 ? "text-amber-300" : "text-emerald-300"
            }`}
          >
            {loading ? "..." : waitingCount}
          </p>
          <p className="mt-1 text-xs text-slate-400">
            {waitingCount > 0 ? "Requieren revisión humana" : "Sin decisiones pendientes"}
          </p>
        </button>
      </section>

      {waiting.length > 0 && (
        <section className="rounded-xl border border-amber-400/35 bg-amber-400/8 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <AlertTriangle className="h-5 w-5 text-amber-300" />
              <h2 className="text-base font-semibold text-white">
                Resultados esperando tu decisión ({waiting.length})
              </h2>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("approvals")}
              className="rounded-lg bg-amber-400/20 px-3 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-400/30"
            >
              Revisar ahora
            </button>
          </div>
          <ul className="mt-3 divide-y divide-amber-400/15 text-sm">
            {waiting.slice(0, 3).map((job) => (
              <li key={job.id} className="flex items-center justify-between gap-4 py-2">
                <span className="truncate text-slate-100">
                  {JOB_TYPE_LABEL[job.type]}: {jobPreview(job)}
                </span>
                <span className="shrink-0 font-mono text-xs text-amber-200/80">
                  {job.result_sha256 ? job.result_sha256.slice(0, 10) : job.id.slice(0, 8)}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="grid gap-6 lg:grid-cols-[1.4fr_0.9fr]">
        <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
          <div className="flex items-center justify-between border-b border-[#232744] px-5 py-3.5">
            <h2 className="text-base font-semibold text-white">Trabajos recientes</h2>
            <button
              type="button"
              onClick={() => onNavigate("agents")}
              className="text-xs font-medium text-[#38BDF8] hover:text-[#7DD3FC]"
            >
              Ver todos
            </button>
          </div>

          {jobs.length === 0 ? (
            <div className="p-6 text-sm text-slate-400">
              No hay trabajos registrados en esta cuenta todavía.
            </div>
          ) : (
            <div className="divide-y divide-[#232744]">
              {jobs.slice(0, 6).map((job) => (
                <div key={job.id} className="flex items-center justify-between gap-4 px-5 py-3">
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-xs font-medium text-[#C4B5FD]">
                        {JOB_TYPE_LABEL[job.type]}
                      </span>
                      <span className="font-mono text-xs text-slate-500">
                        {job.id.slice(0, 8)}
                      </span>
                    </div>
                    <p className="mt-0.5 truncate text-sm text-slate-200">{jobPreview(job)}</p>
                  </div>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <StatusBadge status={job.status} />
                    <span className="text-xs text-slate-500">{formatRelative(job.created_at)}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>

        <div className="space-y-6">
          <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
            <div className="flex items-center justify-between border-b border-[#232744] px-5 py-3.5">
              <div className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-[#38BDF8]" />
                <h2 className="text-base font-semibold text-white">Workers</h2>
              </div>
              <button
                type="button"
                onClick={() => onNavigate("workers")}
                className="text-xs font-medium text-[#38BDF8] hover:text-[#7DD3FC]"
              >
                Gestionar
              </button>
            </div>
            {workers.length === 0 ? (
              <p className="p-5 text-sm text-slate-400">
                Ningún worker registrado. Registra tu PC desde Workers o con{" "}
                <code className="text-slate-300">ponki worker register</code>.
              </p>
            ) : (
              <ul className="divide-y divide-[#232744]">
                {workers.map((worker) => (
                  <li key={worker.id} className="flex items-center justify-between px-5 py-3">
                    <div>
                      <p className="text-sm font-medium text-white">{worker.name}</p>
                      <p className="text-xs text-slate-400">
                        {worker.capabilities.join(", ")}
                      </p>
                    </div>
                    <div className="text-right">
                      <span
                        className={`inline-flex items-center gap-1.5 text-xs font-medium ${
                          worker.online ? "text-emerald-300" : "text-slate-400"
                        }`}
                      >
                        <span
                          className={`h-2 w-2 rounded-full ${
                            worker.online ? "bg-emerald-400" : "bg-slate-500"
                          }`}
                        />
                        {worker.online ? "En línea" : "Desconectado"}
                      </span>
                      <p className="text-[11px] text-slate-500">
                        {formatRelative(worker.last_heartbeat)}
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-white">
              <Terminal className="h-4 w-4 text-[#8B5CF6]" />
              Datos académicos locales
            </div>
            <p className="mt-2 text-sm leading-relaxed text-slate-400">
              Cursos, tareas de UEDi, notas de Obsidian y fechas de clase se mantienen en tu PC
              (ADR-0011). Esta vista no muestra datos simulados; el puente local se integrará en la
              siguiente entrega.
            </p>
            {status && (
              <p className="mt-3 flex items-center gap-1.5 text-xs text-slate-500">
                <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                Hora del servidor: {formatDateTime(status.server_time)}
              </p>
            )}
          </section>
        </div>
      </div>
    </div>
  );
}
