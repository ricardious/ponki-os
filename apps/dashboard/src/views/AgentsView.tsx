import { type FormEvent, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Ban, Plus, Sparkles } from "lucide-react";

import { ApiClientError, type PonkiApiClient } from "../api/client";
import type { AgentMode, JobStatus, JobType, JobView } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { JOB_TYPE_LABEL, formatDateTime, jobPreview } from "../lib/format";

interface AgentsViewProps {
  client: PonkiApiClient;
  jobs: JobView[];
}

const FILTER_OPTIONS: { value: JobStatus | "ALL"; label: string }[] = [
  { value: "ALL", label: "Todos" },
  { value: "QUEUED", label: "En cola" },
  { value: "RUNNING", label: "En curso" },
  { value: "WAITING_APPROVAL", label: "Por aprobar" },
  { value: "COMPLETED", label: "Completados" },
  { value: "FAILED", label: "Fallidos" },
  { value: "REJECTED", label: "Rechazados" },
  { value: "CANCELLED", label: "Cancelados" },
];

export function AgentsView({ client, jobs }: AgentsViewProps) {
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<JobStatus | "ALL">("ALL");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);

  const [jobType, setJobType] = useState<JobType>("echo");
  const [textInput, setTextInput] = useState("");
  const [mode, setMode] = useState<AgentMode>("read_only");
  const [requiresApproval, setRequiresApproval] = useState(true);
  const [timeoutSeconds, setTimeoutSeconds] = useState(900);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const filtered = filter === "ALL" ? jobs : jobs.filter((job) => job.status === filter);
  const selected = filtered.find((job) => job.id === selectedId) ?? filtered[0] ?? null;

  const createMutation = useMutation({
    mutationFn: () => {
      const cleaned = textInput.trim();
      const payload =
        jobType === "echo"
          ? { message: cleaned }
          : {
              prompt: cleaned,
              mode,
              timeout_seconds: timeoutSeconds,
              requires_approval: requiresApproval,
            };
      return client.createJob({ type: jobType, payload });
    },
    onSuccess: (created) => {
      setTextInput("");
      setShowCreate(false);
      setSelectedId(created.id);
      setFeedback({
        kind: "ok",
        text: `Trabajo ${created.id.slice(0, 8)} encolado (${JOB_TYPE_LABEL[created.type]}).`,
      });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onError: (err) => {
      setFeedback({
        kind: "error",
        text: err instanceof ApiClientError ? err.message : "No se pudo crear el trabajo.",
      });
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (jobId: string) => client.cancelJob(jobId, { reason: "Cancelado desde dashboard" }),
    onSuccess: (updated) => {
      setFeedback({ kind: "ok", text: `Trabajo ${updated.id.slice(0, 8)} cancelado.` });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onError: (err) => {
      setFeedback({
        kind: "error",
        text: err instanceof ApiClientError ? err.message : "No se pudo cancelar el trabajo.",
      });
    },
  });

  function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!textInput.trim()) {
      setFeedback({ kind: "error", text: "Escribe un mensaje o prompt antes de encolar." });
      return;
    }
    createMutation.mutate();
  }

  const canCancel =
    selected !== null &&
    (selected.status === "QUEUED" ||
      selected.status === "RUNNING" ||
      selected.status === "WAITING_APPROVAL");

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Filtrar por estado">
          {FILTER_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              role="tab"
              aria-selected={filter === opt.value}
              onClick={() => setFilter(opt.value)}
              className={`rounded-lg px-2.5 py-1.5 text-xs font-medium transition-colors ${
                filter === opt.value
                  ? "bg-[#8B5CF6]/20 text-white ring-1 ring-inset ring-[#8B5CF6]/50"
                  : "bg-[#0F1121] text-slate-400 hover:bg-[#171A30] hover:text-slate-200"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <button
          type="button"
          onClick={() => {
            setShowCreate((prev) => !prev);
            setFeedback(null);
          }}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8]"
        >
          <Plus className="h-4 w-4" />
          Nuevo trabajo
        </button>
      </div>

      {feedback && (
        <div
          role="status"
          className={`rounded-lg border px-4 py-3 text-sm ${
            feedback.kind === "ok"
              ? "border-emerald-400/35 bg-emerald-400/10 text-emerald-200"
              : "border-rose-500/35 bg-rose-500/10 text-rose-200"
          }`}
        >
          {feedback.text}
        </div>
      )}

      {showCreate && (
        <form
          onSubmit={handleCreate}
          className="rounded-xl border border-[#8B5CF6]/40 bg-[#0F1121] p-5 space-y-4"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">Encolar trabajo</h2>
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Cerrar
            </button>
          </div>

          <div className="grid gap-4 sm:grid-cols-3">
            <div>
              <label htmlFor="job-type" className="block text-xs font-medium text-slate-300">
                Tipo
              </label>
              <select
                id="job-type"
                value={jobType}
                onChange={(e) => setJobType(e.target.value as JobType)}
                className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 text-sm text-white"
              >
                <option value="echo">Echo (prueba sin IA)</option>
                <option value="agent_opencode">Agente OpenCode</option>
                <option value="agent_codex">Agente Codex</option>
              </select>
            </div>

            {jobType !== "echo" && (
              <>
                <div>
                  <label htmlFor="agent-mode" className="block text-xs font-medium text-slate-300">
                    Modo de espacio
                  </label>
                  <select
                    id="agent-mode"
                    value={mode}
                    onChange={(e) => setMode(e.target.value as AgentMode)}
                    className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 text-sm text-white"
                  >
                    <option value="read_only">Solo lectura</option>
                    <option value="workspace_write">Escritura aislada</option>
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="agent-timeout"
                    className="block text-xs font-medium text-slate-300"
                  >
                    Límite (segundos)
                  </label>
                  <input
                    id="agent-timeout"
                    type="number"
                    min={60}
                    max={3600}
                    value={timeoutSeconds}
                    onChange={(e) => setTimeoutSeconds(Number(e.target.value))}
                    className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 font-mono text-sm text-white"
                  />
                </div>
              </>
            )}
          </div>

          <div>
            <label htmlFor="job-input" className="block text-xs font-medium text-slate-300">
              {jobType === "echo" ? "Mensaje" : "Prompt para el agente"}
            </label>
            <textarea
              id="job-input"
              rows={3}
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              placeholder={
                jobType === "echo"
                  ? "Comprobar conectividad con mi-pc"
                  : "Describe la tarea aislada (recuerda que el prompt se guarda en la API)"
              }
              className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] p-3 text-sm text-white placeholder:text-slate-500 focus:border-[#38BDF8] focus:outline-none"
            />
          </div>

          {jobType !== "echo" && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-400/25 bg-amber-400/8 px-3.5 py-2.5 text-xs text-amber-200">
              <span className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 shrink-0" />
                Esta ejecución usa tu suscripción de modelo en el worker local y guarda el prompt
                en Neon.
              </span>
              <label className="flex items-center gap-2 text-slate-200">
                <input
                  type="checkbox"
                  checked={requiresApproval}
                  onChange={(e) => setRequiresApproval(e.target.checked)}
                  className="rounded border-[#232744]"
                />
                Pedir aprobación humana
              </label>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowCreate(false)}
              className="rounded-lg border border-[#232744] px-3.5 py-2 text-xs font-medium text-slate-300 hover:bg-[#171A30]"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8] disabled:opacity-60"
            >
              {createMutation.isPending ? "Encolando..." : "Crear trabajo"}
            </button>
          </div>
        </form>
      )}

      <div className="grid gap-6 lg:grid-cols-[1.1fr_1fr]">
        <section className="overflow-hidden rounded-xl border border-[#232744] bg-[#0F1121]">
          {filtered.length === 0 ? (
            <p className="p-6 text-sm text-slate-400">
              No hay trabajos en este filtro.
            </p>
          ) : (
            <div className="divide-y divide-[#232744]">
              {filtered.map((job) => {
                const isSelected = selected?.id === job.id;
                return (
                  <button
                    key={job.id}
                    type="button"
                    onClick={() => setSelectedId(job.id)}
                    className={`flex w-full items-start justify-between gap-4 px-4 py-3 text-left transition-colors ${
                      isSelected ? "bg-[#8B5CF6]/15" : "hover:bg-[#171A30]"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-medium text-[#C4B5FD]">
                          {JOB_TYPE_LABEL[job.type]}
                        </span>
                        <span className="font-mono text-xs text-slate-500">
                          {job.id.slice(0, 8)}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-sm text-slate-100">{jobPreview(job)}</p>
                      <p className="mt-0.5 text-xs text-slate-500">
                        {formatDateTime(job.created_at)}
                      </p>
                    </div>
                    <StatusBadge status={job.status} />
                  </button>
                );
              })}
            </div>
          )}
        </section>

        <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-5">
          {selected ? (
            <div className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#232744] pb-3.5">
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-base font-semibold text-white">
                      {JOB_TYPE_LABEL[selected.type]}
                    </h2>
                    <StatusBadge status={selected.status} />
                  </div>
                  <p className="mt-1 font-mono text-xs text-slate-400">{selected.id}</p>
                </div>

                {canCancel && (
                  <button
                    type="button"
                    disabled={cancelMutation.isPending}
                    onClick={() => cancelMutation.mutate(selected.id)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-1.5 text-xs font-medium text-rose-200 hover:bg-rose-500/20 disabled:opacity-60"
                  >
                    <Ban className="h-3.5 w-3.5" />
                    Cancelar trabajo
                  </button>
                )}
              </div>

              <dl className="grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-slate-400">Intentos</dt>
                  <dd className="mt-0.5 font-mono text-slate-200">
                    {selected.attempts} / {selected.max_attempts}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-400">Prioridad</dt>
                  <dd className="mt-0.5 font-mono text-slate-200">{selected.priority}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Creado</dt>
                  <dd className="mt-0.5 text-slate-200">{formatDateTime(selected.created_at)}</dd>
                </div>
                <div>
                  <dt className="text-slate-400">Completado</dt>
                  <dd className="mt-0.5 text-slate-200">{formatDateTime(selected.completed_at)}</dd>
                </div>
              </dl>

              <div>
                <h3 className="text-xs font-medium text-slate-400">Payload</h3>
                <pre className="mt-1 max-h-40 overflow-auto rounded-lg border border-[#232744] bg-[#070812] p-3 font-mono text-xs text-slate-200">
                  {JSON.stringify(selected.payload, null, 2)}
                </pre>
              </div>

              {selected.result && (
                <div>
                  <h3 className="text-xs font-medium text-slate-400">Resultado</h3>
                  <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap rounded-lg border border-[#232744] bg-[#070812] p-3 font-mono text-xs text-slate-100">
                    {JSON.stringify(selected.result, null, 2)}
                  </pre>
                </div>
              )}

              {selected.error && (
                <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 p-3 text-xs text-rose-200">
                  <p className="font-mono font-semibold">{selected.error.code}</p>
                  <p className="mt-1">{selected.error.message}</p>
                </div>
              )}
            </div>
          ) : (
            <p className="text-sm text-slate-400">Selecciona un trabajo para ver sus detalles.</p>
          )}
        </section>
      </div>
    </div>
  );
}
