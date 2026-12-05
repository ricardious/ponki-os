import { type FormEvent, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Plus } from "lucide-react";

import { ApiClientError, type PonkiApiClient } from "../api/client";
import type { Capability, WorkerRegisterResponse, WorkerView } from "../api/types";
import { formatDateTime, formatRelative } from "../lib/format";

interface WorkersViewProps {
  client: PonkiApiClient;
  workers: WorkerView[];
}

const ALL_CAPABILITIES: { id: Capability; label: string }[] = [
  { id: "echo", label: "echo" },
  { id: "agent_opencode", label: "agent_opencode" },
  { id: "agent_codex", label: "agent_codex" },
];

export function WorkersView({ client, workers }: WorkersViewProps) {
  const queryClient = useQueryClient();
  const [showEnroll, setShowEnroll] = useState(false);
  const [name, setName] = useState("");
  const [capabilities, setCapabilities] = useState<Capability[]>(["echo", "agent_opencode"]);
  const [ttlDays, setTtlDays] = useState(30);
  const [enrolled, setEnrolled] = useState<WorkerRegisterResponse | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const registerMutation = useMutation({
    mutationFn: () =>
      client.registerWorker({
        name: name.trim(),
        capabilities,
        token_ttl_days: ttlDays,
      }),
    onSuccess: (response) => {
      setEnrolled(response);
      setName("");
      setShowEnroll(false);
      setError(null);
      void queryClient.invalidateQueries({ queryKey: ["workers"] });
      void queryClient.invalidateQueries({ queryKey: ["status"] });
    },
    onError: (err) => {
      setError(err instanceof ApiClientError ? err.message : "No se pudo registrar el worker.");
    },
  });

  function toggleCapability(cap: Capability) {
    setCapabilities((prev) =>
      prev.includes(cap) ? prev.filter((item) => item !== cap) : [...prev, cap],
    );
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setError("Escribe un nombre para la PC (por ejemplo: mi-pc).");
      return;
    }
    if (capabilities.length === 0) {
      setError("Selecciona al menos una capacidad.");
      return;
    }
    registerMutation.mutate();
  }

  async function copyToken(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-400">
          El estado en línea se deriva del último heartbeat dentro de la ventana eco (35 min).
        </p>
        <button
          type="button"
          onClick={() => {
            setShowEnroll((prev) => !prev);
            setError(null);
          }}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#2563EB] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8]"
        >
          <Plus className="h-4 w-4" />
          Registrar worker
        </button>
      </div>

      {enrolled && (
        <div
          role="status"
          className="rounded-xl border border-emerald-400/35 bg-emerald-400/10 p-5 space-y-3"
        >
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-emerald-200">
              Worker «{enrolled.worker.name}» registrado — copia el token ahora
            </h2>
            <button
              type="button"
              onClick={() => setEnrolled(null)}
              className="text-xs text-emerald-200/80 hover:text-white"
            >
              Ocultar
            </button>
          </div>
          <p className="text-xs text-emerald-100/90">
            Este token solo se muestra una vez y vence el{" "}
            {formatDateTime(enrolled.token_expires_at)}.
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 overflow-x-auto rounded-lg border border-emerald-400/30 bg-[#070812] px-3 py-2 font-mono text-xs text-emerald-200">
              {enrolled.token}
            </code>
            <button
              type="button"
              onClick={() => void copyToken(enrolled.token)}
              className="inline-flex items-center gap-1 rounded-lg border border-emerald-400/40 px-3 py-2 text-xs font-medium text-emerald-200 hover:bg-emerald-400/15"
            >
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copied ? "Copiado" : "Copiar"}
            </button>
          </div>
        </div>
      )}

      {showEnroll && (
        <form
          onSubmit={handleSubmit}
          className="rounded-xl border border-[#8B5CF6]/40 bg-[#0F1121] p-5 space-y-4"
        >
          <h2 className="text-base font-semibold text-white">Nuevo worker local</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="worker-name" className="block text-xs font-medium text-slate-300">
                Nombre
              </label>
              <input
                id="worker-name"
                type="text"
                maxLength={64}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="mi-pc"
                className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 text-sm text-white focus:border-[#38BDF8] focus:outline-none"
              />
            </div>

            <div>
              <label htmlFor="worker-ttl" className="block text-xs font-medium text-slate-300">
                Vigencia del token (días)
              </label>
              <input
                id="worker-ttl"
                type="number"
                min={1}
                max={90}
                value={ttlDays}
                onChange={(e) => setTtlDays(Number(e.target.value))}
                className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 font-mono text-sm text-white"
              />
            </div>
          </div>

          <div>
            <span className="block text-xs font-medium text-slate-300">Capacidades permitidas</span>
            <div className="mt-2 flex flex-wrap gap-3">
              {ALL_CAPABILITIES.map((cap) => (
                <label
                  key={cap.id}
                  className="flex items-center gap-2 rounded-lg border border-[#232744] bg-[#070812] px-3 py-1.5 font-mono text-xs text-slate-200"
                >
                  <input
                    type="checkbox"
                    checked={capabilities.includes(cap.id)}
                    onChange={() => toggleCapability(cap.id)}
                  />
                  {cap.label}
                </label>
              ))}
            </div>
          </div>

          {error && (
            <p role="alert" className="text-xs text-rose-300">
              {error}
            </p>
          )}

          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowEnroll(false)}
              className="rounded-lg border border-[#232744] px-3.5 py-2 text-xs text-slate-300 hover:bg-[#171A30]"
            >
              Cancelar
            </button>
            <button
              type="submit"
              disabled={registerMutation.isPending}
              className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8] disabled:opacity-60"
            >
              {registerMutation.isPending ? "Registrando..." : "Emitir token"}
            </button>
          </div>
        </form>
      )}

      <section className="overflow-x-auto rounded-xl border border-[#232744] bg-[#0F1121]">
        {workers.length === 0 ? (
          <p className="p-6 text-sm text-slate-400">
            No hay workers registrados todavía.
          </p>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-[#232744] text-xs text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Worker</th>
                <th className="px-4 py-3 font-medium">Estado</th>
                <th className="px-4 py-3 font-medium">Capacidades</th>
                <th className="px-4 py-3 font-medium">Último heartbeat</th>
                <th className="px-4 py-3 font-medium">Creado</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#232744]">
              {workers.map((worker) => (
                <tr key={worker.id} className="hover:bg-[#171A30]/50">
                  <td className="px-4 py-3">
                    <p className="font-medium text-white">{worker.name}</p>
                    <p className="font-mono text-xs text-slate-500">{worker.id}</p>
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium ${
                        !worker.enabled
                          ? "border-rose-500/35 bg-rose-500/10 text-rose-300"
                          : worker.online
                            ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-300"
                            : "border-slate-600/40 bg-slate-600/10 text-slate-400"
                      }`}
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${
                          !worker.enabled
                            ? "bg-rose-400"
                            : worker.online
                              ? "bg-emerald-400"
                              : "bg-slate-500"
                        }`}
                      />
                      {!worker.enabled ? "Deshabilitado" : worker.online ? "En línea" : "Offline"}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap gap-1">
                      {worker.capabilities.map((cap) => (
                        <span
                          key={cap}
                          className="rounded border border-[#232744] bg-[#070812] px-1.5 py-0.5 font-mono text-xs text-slate-300"
                        >
                          {cap}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-300">
                    <div>{formatRelative(worker.last_heartbeat)}</div>
                    <div className="text-slate-500">{formatDateTime(worker.last_heartbeat)}</div>
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-400">
                    {formatDateTime(worker.created_at)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
