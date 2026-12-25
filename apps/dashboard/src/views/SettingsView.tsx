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
      <section className="border border-line-strong/70 p-6 space-y-4">
        <h2 className="text-base font-semibold text-fg">Conexión al plano de control</h2>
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
        <div className="border-t border-line pt-4">
          <button
            type="button"
            onClick={onSignOut}
            className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
          >
            Cerrar sesión y borrar los tokens de este navegador
          </button>
        </div>
      </section>

      <form
        onSubmit={handleSave}
        className="border border-line-strong/70 p-6 space-y-4"
      >
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-fg">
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
                : "border-line bg-sunken text-slate-400"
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
              className="mt-1 w-full border border-line bg-sunken/70 px-3 py-2 font-mono text-sm text-fg focus:border-live focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="bridge-token" className="block text-xs font-medium text-slate-300">
              Token local (automático con `ponki dashboard open`)
            </label>
            <input
              id="bridge-token"
              type="password"
              value={bridgeToken}
              onChange={(e) => setBridgeToken(e.target.value)}
              autoComplete="off"
              placeholder="Déjalo vacío para desconectar"
              className="mt-1 w-full border border-line bg-sunken/70 px-3 py-2 font-mono text-sm text-fg focus:border-accent focus:outline-none"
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
          className="rounded-lg bg-accent px-4 py-2 text-xs text-ink font-semibold hover:bg-accent-strong disabled:opacity-60"
        >
          {testing ? "Verificando..." : "Guardar y verificar puente"}
        </button>
      </form>
    </div>
  );
}
