import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, FileCode2, ShieldAlert, X } from "lucide-react";

import { ApiClientError, type PonkiApiClient } from "../api/client";
import type { JobView } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { JOB_TYPE_LABEL, formatBytes, formatDateTime, jobPreview } from "../lib/format";

interface ApprovalsViewProps {
  client: PonkiApiClient;
  jobs: JobView[];
}

export function ApprovalsView({ client, jobs }: ApprovalsViewProps) {
  const queryClient = useQueryClient();
  const waiting = jobs.filter((job) => job.status === "WAITING_APPROVAL");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const selected = waiting.find((job) => job.id === selectedId) ?? waiting[0] ?? null;

  const artifactsQuery = useQuery({
    queryKey: ["artifacts", selected?.id],
    queryFn: () => client.listArtifacts(selected!.id),
    enabled: Boolean(selected),
  });

  const decideMutation = useMutation({
    mutationFn: async (params: { job: JobView; approve: boolean; noteText: string }) => {
      if (!params.job.result_sha256) {
        throw new Error("El trabajo no tiene result_sha256 disponible.");
      }
      const body = {
        subject_sha256: params.job.result_sha256,
        note: params.noteText.trim() || undefined,
      };
      return params.approve
        ? client.approveJob(params.job.id, body)
        : client.rejectJob(params.job.id, body);
    },
    onSuccess: (updated, variables) => {
      setNote("");
      setFeedback({
        kind: "ok",
        text: variables.approve
          ? `Trabajo ${updated.id.slice(0, 8)} aprobado (${updated.status}).`
          : `Trabajo ${updated.id.slice(0, 8)} rechazado (${updated.status}).`,
      });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      void queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onError: (err) => {
      const msg =
        err instanceof ApiClientError
          ? err.message
          : err instanceof Error
            ? err.message
            : "No se pudo registrar la decisión.";
      setFeedback({ kind: "error", text: msg });
    },
  });

  if (waiting.length === 0) {
    return (
      <div className="space-y-4">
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
        <div className="rounded-xl border border-[#232744] bg-[#0F1121] p-8">
          <h2 className="text-base font-semibold text-white">Sin aprobaciones pendientes</h2>
          <p className="mt-2 max-w-xl text-sm text-slate-400">
            Cuando un agente termine un trabajo con revisión requerida, aparecerá aquí con su
            resumen, sus artefactos y el hash SHA-256 exacto antes de aceptar o rechazar.
          </p>
        </div>
      </div>
    );
  }

  const summary =
    selected?.result && typeof selected.result.summary === "string"
      ? selected.result.summary
      : selected?.result
        ? JSON.stringify(selected.result, null, 2)
        : "Sin resumen.";

  return (
    <div className="space-y-4">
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

      <div className="grid gap-6 lg:grid-cols-[0.85fr_1.35fr]">
        <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
          <div className="border-b border-[#232744] px-4 py-3">
            <h2 className="text-sm font-semibold text-white">
              Pendientes ({waiting.length})
            </h2>
          </div>
          <ul className="divide-y divide-[#232744]">
            {waiting.map((job) => {
              const isSelected = selected?.id === job.id;
              return (
                <li key={job.id}>
                  <button
                    type="button"
                    onClick={() => {
                      setSelectedId(job.id);
                      setFeedback(null);
                    }}
                    className={`w-full px-4 py-3.5 text-left transition-colors ${
                      isSelected ? "bg-[#8B5CF6]/15" : "hover:bg-[#171A30]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-medium text-[#C4B5FD]">
                        {JOB_TYPE_LABEL[job.type]}
                      </span>
                      <span className="font-mono text-xs text-slate-500">
                        {job.id.slice(0, 8)}
                      </span>
                    </div>
                    <p className="mt-1 line-clamp-2 text-sm text-slate-100">{jobPreview(job)}</p>
                    <p className="mt-1 text-xs text-slate-500">
                      {formatDateTime(job.updated_at)}
                    </p>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>

        {selected && (
          <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#232744] pb-4">
              <div>
                <div className="flex items-center gap-2.5">
                  <h2 className="text-lg font-semibold text-white">
                    {JOB_TYPE_LABEL[selected.type]}
                  </h2>
                  <StatusBadge status={selected.status} />
                </div>
                <p className="mt-1 font-mono text-xs text-slate-400">ID: {selected.id}</p>
              </div>
              {selected.result_sha256 && (
                <div className="rounded-md border border-[#232744] bg-[#070812] px-2.5 py-1.5 text-right">
                  <p className="text-[11px] text-slate-400">SHA-256 del resultado</p>
                  <p className="font-mono text-xs text-[#38BDF8]">
                    {selected.result_sha256.slice(0, 16)}
                  </p>
                </div>
              )}
            </div>

            <div>
              <h3 className="text-xs font-medium text-slate-400">Prompt enviado</h3>
              <p className="mt-1.5 whitespace-pre-wrap rounded-lg border border-[#232744] bg-[#070812] p-3.5 text-sm text-slate-200">
                {jobPreview(selected)}
              </p>
            </div>

            <div>
              <h3 className="text-xs font-medium text-slate-400">
                Resultado del agente (dato no confiable)
              </h3>
              <pre className="mt-1.5 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-[#232744] bg-[#070812] p-3.5 font-sans text-sm leading-relaxed text-slate-100">
                {summary}
              </pre>
            </div>

            <div>
              <div className="flex items-center gap-2 text-xs font-medium text-slate-400">
                <FileCode2 className="h-3.5 w-3.5 text-[#38BDF8]" />
                Artefactos locales (archivos permanecen en tu PC)
              </div>
              {artifactsQuery.isLoading ? (
                <p className="mt-2 text-xs text-slate-400">Cargando artefactos...</p>
              ) : artifactsQuery.data && artifactsQuery.data.items.length > 0 ? (
                <ul className="mt-2 divide-y divide-[#232744] rounded-lg border border-[#232744] bg-[#070812] text-xs">
                  {artifactsQuery.data.items.map((art) => (
                    <li
                      key={art.id}
                      className="flex flex-wrap items-center justify-between gap-2 px-3 py-2"
                    >
                      <span className="font-mono text-slate-200">{art.name}</span>
                      <span className="font-mono text-slate-400">
                        {formatBytes(art.size_bytes)} / {art.sha256.slice(0, 12)}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1.5 text-xs text-slate-500">Sin archivos adjuntos.</p>
              )}
            </div>

            <div className="border-t border-[#232744] pt-4 space-y-4">
              <div className="flex items-start gap-2 rounded-lg border border-[#8B5CF6]/25 bg-[#8B5CF6]/8 px-3 py-2 text-xs text-slate-300">
                <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-[#C4B5FD]" />
                <span>
                  Aprobar acepta esta versión exacta ligada al hash SHA-256; nunca ejecuta entregas
                  en UEDi ni acciones externas.
                </span>
              </div>

              <div>
                <label htmlFor="decision-note" className="block text-xs font-medium text-slate-300">
                  Nota de decisión (opcional)
                </label>
                <input
                  id="decision-note"
                  type="text"
                  maxLength={500}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="Motivo o comentario breve"
                  className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 text-sm text-white placeholder:text-slate-500 focus:border-[#38BDF8] focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap gap-3">
                <button
                  type="button"
                  disabled={decideMutation.isPending || !selected.result_sha256}
                  onClick={() =>
                    decideMutation.mutate({ job: selected, approve: true, noteText: note })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-emerald-500 disabled:opacity-60"
                >
                  <Check className="h-4 w-4" />
                  Aprobar resultado
                </button>
                <button
                  type="button"
                  disabled={decideMutation.isPending || !selected.result_sha256}
                  onClick={() =>
                    decideMutation.mutate({ job: selected, approve: false, noteText: note })
                  }
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-sm font-medium text-rose-200 transition-colors hover:bg-rose-500/20 disabled:opacity-60"
                >
                  <X className="h-4 w-4" />
                  Rechazar resultado
                </button>
              </div>
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
