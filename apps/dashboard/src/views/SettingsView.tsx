import { type FormEvent, useState } from "react";

import { ApiClientError, normalizeBaseUrl } from "../api/client";
import { createLocalBridgeClient } from "../api/local";
import type { StatusResponse } from "../api/types";
import type { AdminSession } from "../auth/session";
import { formatDateTime } from "../lib/format";

interface SettingsViewProps {
  session: AdminSession;
  status: StatusResponse | undefined;
  bridgeOnline: boolean;
  onUpdateBridge: (url: string, token: string) => void;
  onSignOut: () => void;
}

export function SettingsView({
  session,
  status,
  bridgeOnline,
  onUpdateBridge,
  onSignOut,
}: SettingsViewProps) {
  const [bridgeUrl, setBridgeUrl] = useState(session.localBridgeUrl);
  const [bridgeToken, setBridgeToken] = useState(session.localBridgeToken);
  const [testing, setTesting] = useState(false);
  const [feedback, setFeedback] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  async function handleSave(event: FormEvent) {
    event.preventDefault();
    const cleanedUrl = normalizeBaseUrl(bridgeUrl);
    const cleanedToken = bridgeToken.trim();
    if (!cleanedToken) {
      onUpdateBridge(cleanedUrl, "");
      setFeedback({ kind: "ok", text: "Puente local desconectado en esta pestaña." });
      return;
    }
    setTesting(true);
    setFeedback(null);
    try {
      await createLocalBridgeClient(cleanedUrl, cleanedToken).health();
      onUpdateBridge(cleanedUrl, cleanedToken);
      setFeedback({ kind: "ok", text: "Puente local conectado y verificado." });
    } catch (err) {
      setFeedback({
        kind: "error",
        text: err instanceof ApiClientError ? err.message : "No se pudo verificar el puente local.",
      });
    } finally {
      setTesting(false);
    }
  }

  return (
    <div className="max-w-2xl space-y-6">
      <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 space-y-4">
        <h2 className="text-base font-semibold text-white">Conexión al plano de control</h2>
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-xs text-slate-400">URL de la API</dt>
            <dd className="mt-0.5 font-mono text-xs text-slate-100">{session.apiUrl}</dd>
          </div>
          <div>
            <dt className="text-xs text-slate-400">Versión de API / Contratos</dt>
            <dd className="mt-0.5 font-mono text-xs text-slate-100">
              {status ? `${status.api_version} / ${status.contracts_version}` : "Sin datos"}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-400">Base de datos</dt>
            <dd className="mt-0.5 text-xs text-slate-100">
              {status ? (status.database === "ok" ? "Conectada" : "No disponible") : "—"}
            </dd>
          </div>
          <div>
            <dt className="text-xs text-slate-400">Última respuesta del servidor</dt>
            <dd className="mt-0.5 text-xs text-slate-100">
              {formatDateTime(status?.server_time)}
            </dd>
          </div>
        </dl>
        <div className="border-t border-[#232744] pt-4">
          <button
            type="button"
            onClick={onSignOut}
            className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
          >
            Desconectar y borrar tokens de esta pestaña
          </button>
        </div>
      </section>

      <form
        onSubmit={handleSave}
        className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 space-y-4"
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white">
              Puente académico local (ADR-0025)
            </h2>
            <p className="mt-1 text-xs text-slate-400">
              Sirve cursos, tareas, calendario y notas en solo lectura desde 127.0.0.1.
            </p>
          </div>
          <span
            className={`rounded-md border px-2 py-0.5 text-xs ${
              bridgeOnline
                ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-300"
                : "border-[#232744] bg-[#070812] text-slate-400"
            }`}
          >
            {bridgeOnline ? "Conectado" : "Desconectado"}
          </span>
        </div>

        <div className="space-y-3">
          <div>
            <label htmlFor="bridge-url" className="block text-xs font-medium text-slate-300">
              URL local
            </label>
            <input
              id="bridge-url"
              type="text"
              value={bridgeUrl}
              onChange={(e) => setBridgeUrl(e.target.value)}
              className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 font-mono text-sm text-white focus:border-[#38BDF8] focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="bridge-token" className="block text-xs font-medium text-slate-300">
              Token local (`uv run ponki dashboard token`)
            </label>
            <input
              id="bridge-token"
              type="password"
              value={bridgeToken}
              onChange={(e) => setBridgeToken(e.target.value)}
              autoComplete="off"
              placeholder="Déjalo vacío para desconectar"
              className="mt-1 w-full rounded-lg border border-[#232744] bg-[#070812] px-3 py-2 font-mono text-sm text-white focus:border-[#8B5CF6] focus:outline-none"
            />
          </div>
        </div>

        {feedback && (
          <p
            role="status"
            className={`text-xs ${
              feedback.kind === "ok" ? "text-emerald-300" : "text-rose-300"
            }`}
          >
            {feedback.text}
          </p>
        )}

        <button
          type="submit"
          disabled={testing}
          className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8] disabled:opacity-60"
        >
          {testing ? "Verificando..." : "Guardar y verificar puente"}
        </button>
      </form>
    </div>
  );
}
