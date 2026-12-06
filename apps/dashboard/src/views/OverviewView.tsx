import type { LocalCalendarEvent } from "../api/local";
import type { JobStatus, JobView, StatusResponse, WorkerView } from "../api/types";
import { Key, Pane } from "../components/Pane";
import type { NavSection } from "../components/Shell";
import { JOB_STATUS_META, JOB_TYPE_LABEL, formatRelative, jobPreview } from "../lib/format";

interface OverviewViewProps {
  status: StatusResponse | undefined;
  workers: WorkerView[];
  jobs: JobView[];
  loading: boolean;
  error: string | null;
  bridgeOnline: boolean;
  upcoming: LocalCalendarEvent[] | null;
  onNavigate: (section: NavSection) => void;
  onOpenApproval: (jobId: string) => void;
}

const STATUS_GLYPH: Record<JobStatus, { glyph: string; tone: string }> = {
  QUEUED: { glyph: "○", tone: "text-slate-400" },
  RUNNING: { glyph: "●", tone: "text-live" },
  WAITING_APPROVAL: { glyph: "◆", tone: "text-accent" },
  COMPLETED: { glyph: "✓", tone: "text-emerald-400" },
  REJECTED: { glyph: "✗", tone: "text-rose-400" },
  FAILED: { glyph: "✗", tone: "text-rose-500" },
  CANCELLED: { glyph: "–", tone: "text-slate-500" },
};

type Health = "ok" | "warn" | "off";

const HEALTH_DOT: Record<Health, string> = {
  ok: "bg-live text-live animate-pulse-live",
  warn: "bg-amber-400",
  off: "bg-slate-600",
};

const dayFormat = new Intl.DateTimeFormat("es-GT", { weekday: "short", day: "numeric" });
const timeFormat = new Intl.DateTimeFormat("es-GT", { hour: "2-digit", minute: "2-digit", hour12: false });

export function OverviewView({
  status,
  workers,
  jobs,
  loading,
  error,
  bridgeOnline,
  upcoming,
  onNavigate,
  onOpenApproval,
}: OverviewViewProps) {
  if (error) {
    return (
      <div role="alert" className="border border-rose-500/50 px-4 py-3 font-mono text-sm text-rose-300">
        <span className="text-rose-500">error:</span> {error}
      </div>
    );
  }

  const waiting = jobs.filter((job) => job.status === "WAITING_APPROVAL");
  const running = status?.jobs_by_status.RUNNING ?? 0;
  const queued = status?.jobs_by_status.QUEUED ?? 0;
  const waitingCount = status?.jobs_by_status.WAITING_APPROVAL ?? waiting.length;
  const onlineWorkers = status?.workers_online ?? workers.filter((w) => w.online).length;
  const dbOk = status?.database === "ok";
  const lastHeartbeat = workers
    .map((w) => w.last_heartbeat)
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1);

  const systemRows: { name: string; health: Health; value: string }[] = [
    {
      name: "neon",
      health: dbOk ? "ok" : status ? "warn" : "off",
      value: loading ? "…" : dbOk ? "Conectada" : "No disponible",
    },
    {
      name: "api",
      health: status ? "ok" : "off",
      value: status ? `v${status.api_version}` : "sin respuesta",
    },
    {
      name: "workers",
      health: onlineWorkers > 0 ? "ok" : workers.length > 0 ? "warn" : "off",
      value: `${onlineWorkers}/${workers.length} en línea`,
    },
    {
      name: "puente",
      health: bridgeOnline ? "ok" : "off",
      value: bridgeOnline ? "activo" : "apagado",
    },
  ];

  return (
    <div className="grid gap-x-5 gap-y-8 font-mono text-[12.5px] lg:grid-cols-[minmax(0,1fr)_330px]">
      {/* Left column: what needs you, then what is moving. */}
      <div className="min-w-0 space-y-8">
        <Pane
          title="esperando tu decisión"
          tone={waiting.length > 0 ? "accent" : "default"}
          meta={
            <span className={waitingCount > 0 ? "glow font-semibold text-accent" : ""}>
              [{loading ? "…" : waitingCount}]
            </span>
          }
          footer={
            waiting.length > 0 ? (
              <span>
                <Key>clic</Key> revisar resultado, artefactos y hash
              </span>
            ) : undefined
          }
          bodyClassName="pb-4"
        >
          {waiting.length === 0 ? (
            <p className="px-4 py-2 text-muted">
              <span className="text-emerald-400">✓</span> nada pendiente. Los resultados que
              requieran tu aprobación aparecerán aquí.
            </p>
          ) : (
            <ul>
              {waiting.slice(0, 5).map((job, index) => (
                <li key={job.id}>
                  <button
                    type="button"
                    onClick={() => onOpenApproval(job.id)}
                    className="group grid w-full grid-cols-[1rem_5rem_minmax(0,1fr)] items-baseline gap-x-2 px-4 py-1.5 text-left hover:bg-accent/[0.08] sm:grid-cols-[1rem_5rem_minmax(0,1fr)_auto]"
                  >
                    <span className="text-accent" aria-hidden="true">
                      {index === 0 ? "▸" : ""}
                    </span>
                    <span className="text-accent-soft">{JOB_TYPE_LABEL[job.type].toLowerCase()}</span>
                    <span className="truncate text-fg">{jobPreview(job)}</span>
                    <span className="hidden text-faint group-hover:text-accent sm:inline">
                      {job.result_sha256 ? job.result_sha256.slice(0, 8) : job.id.slice(0, 8)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Pane>

        <Pane
          title="Trabajos recientes"
          meta={
            <span>
              <span className="text-live">{running}</span> en curso,{" "}
              <span className="text-fg">{queued}</span> en cola
            </span>
          }
          footer={
            <button type="button" onClick={() => onNavigate("agents")} className="hover:text-accent">
              <Key>2</Key> ver todos y crear
            </button>
          }
          bodyClassName="pb-4"
        >
          {jobs.length === 0 ? (
            <p className="px-4 py-2 text-muted">
              Todavía no hay trabajos. Pulsa <span className="text-accent">2</span> para crear uno.
            </p>
          ) : (
            <ul>
              {jobs.slice(0, 9).map((job) => {
                const glyph = STATUS_GLYPH[job.status];
                const meta = JOB_STATUS_META[job.status];
                return (
                  <li
                    key={job.id}
                    className="grid grid-cols-[1rem_5rem_minmax(0,1fr)_auto] items-baseline gap-x-2 px-4 py-1.5 sm:grid-cols-[1rem_5rem_minmax(0,1fr)_10.5rem_6.5rem]"
                  >
                    <span
                      className={`${glyph.tone} ${job.status === "RUNNING" ? "animate-pulse" : ""}`}
                      title={meta.label}
                      aria-hidden="true"
                    >
                      {glyph.glyph}
                    </span>
                    <span className="text-muted">{JOB_TYPE_LABEL[job.type].toLowerCase()}</span>
                    <span className="truncate text-fg">{jobPreview(job)}</span>
                    <span className={`hidden truncate sm:block ${meta.badge}`}>
                      {meta.label.toLowerCase()}
                    </span>
                    <span className="whitespace-nowrap text-right text-faint">
                      <span className="sr-only sm:hidden">{meta.label}, </span>
                      {formatRelative(job.created_at)}
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </Pane>
      </div>

      {/* Right column: machine state and the academic week. */}
      <div className="min-w-0 space-y-8">
        <Pane title="sistema" bodyClassName="pb-4">
          <dl className="px-4">
            {systemRows.map((row) => (
              <div key={row.name} className="flex items-baseline gap-2 py-1">
                <dt className="shrink-0 text-muted">{row.name}</dt>
                <span
                  className="min-w-4 flex-1 translate-y-[-3px] border-b border-dotted border-line-strong"
                  aria-hidden="true"
                />
                <dd className="flex shrink-0 items-center gap-2 text-fg">
                  {row.value}
                  <span className={`h-1.5 w-1.5 rounded-full ${HEALTH_DOT[row.health]}`} aria-hidden="true" />
                </dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 border-t border-line px-4 pt-2 text-[11px] leading-relaxed text-faint">
            {lastHeartbeat
              ? `último heartbeat ${formatRelative(lastHeartbeat)}`
              : "ningún worker ha enviado heartbeat"}
            <br />
            los datos académicos nunca salen de tu PC
          </p>
        </Pane>

        <Pane
          title="próximas fechas"
          meta={bridgeOnline && upcoming ? `[${upcoming.length}]` : undefined}
          footer={
            bridgeOnline ? (
              <button type="button" onClick={() => onNavigate("calendar")} className="hover:text-accent">
                <Key>7</Key> plan semanal
              </button>
            ) : undefined
          }
          bodyClassName="pb-4"
        >
          {!bridgeOnline ? (
            <div className="px-4 py-1 text-muted">
              <p>
                <span className="text-slate-500">○</span> puente local apagado
              </p>
              <p className="mt-1.5 text-[11.5px] text-faint">
                en tu PC: <span className="text-slate-300">uv run ponki dashboard serve</span>
              </p>
              <button
                type="button"
                onClick={() => onNavigate("settings")}
                className="mt-2.5 text-accent hover:text-accent-strong"
              >
                <Key>,</Key> conectar
              </button>
            </div>
          ) : !upcoming ? (
            <p className="px-4 py-1 text-faint">leyendo calendario local…</p>
          ) : upcoming.length === 0 ? (
            <p className="px-4 py-1 text-muted">Sin entregas ni exámenes próximos.</p>
          ) : (
            <ul>
              {upcoming.slice(0, 6).map((event) => {
                const when = new Date(event.when);
                const valid = !Number.isNaN(when.getTime());
                return (
                  <li key={event.id} className="grid grid-cols-[4rem_minmax(0,1fr)] gap-x-2 px-4 py-1.5">
                    <span className={event.is_exam ? "text-accent" : "text-muted"}>
                      {valid ? dayFormat.format(when) : "—"}
                      {valid && event.timed && (
                        <span className="block text-[11px] text-faint">{timeFormat.format(when)}</span>
                      )}
                    </span>
                    <span className="min-w-0">
                      <span className={`block truncate ${event.is_exam ? "text-accent-soft" : "text-fg"}`}>
                        {event.is_exam && <span className="text-accent">! </span>}
                        {event.title}
                      </span>
                      <span className="block truncate text-[11px] text-faint">{event.course}</span>
                    </span>
                  </li>
                );
              })}
            </ul>
          )}
        </Pane>

        <Pane
          title="workers"
          footer={
            <button type="button" onClick={() => onNavigate("workers")} className="hover:text-accent">
              <Key>3</Key> gestionar
            </button>
          }
          bodyClassName="pb-4"
        >
          {workers.length === 0 ? (
            <p className="px-4 py-1 text-muted">
              Ningún worker registrado. Usa{" "}
              <span className="text-slate-300">ponki worker register</span>.
            </p>
          ) : (
            <ul>
              {workers.map((worker) => (
                <li key={worker.id} className="flex items-baseline justify-between gap-3 px-4 py-1.5">
                  <span className="flex min-w-0 items-baseline gap-2">
                    <span className={worker.online ? "text-live" : "text-slate-600"} aria-hidden="true">
                      {worker.online ? "●" : "○"}
                    </span>
                    <span className="truncate text-fg">{worker.name}</span>
                  </span>
                  <span className={`shrink-0 text-[11.5px] ${worker.online ? "text-live" : "text-faint"}`}>
                    {worker.online ? "en línea" : formatRelative(worker.last_heartbeat)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </Pane>
      </div>
    </div>
  );
}
