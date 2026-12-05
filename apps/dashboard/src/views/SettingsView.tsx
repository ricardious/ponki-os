import { type FormEvent, useState } from "react";

import type { StatusResponse } from "../api/types";
import type { AdminSession } from "../auth/session";
import { formatDateTime } from "../lib/format";

interface SettingsViewProps {
  session: AdminSession;
  status: StatusResponse | undefined;
  onUpdateBridgeUrl: (url: string) => void;
  onSignOut: () => void;
}

export function SettingsView({
  session,
  status,
  onUpdateBridgeUrl,
  onSignOut,
}: SettingsViewProps) {
  const [bridgeUrl, setBridgeUrl] = useState(session.localBridgeUrl);
  const [saved, setSaved] = useState(false);

  function handleSave(event: FormEvent) {
    event.preventDefault();
    onUpdateBridgeUrl(bridgeUrl.trim());
    setSaved(true);
    setTimeout(() => setSaved(false), 2000);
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
            Desconectar y borrar token de esta pestaña
          </button>
        </div>
      </section>

      <form
        onSubmit={handleSave}
        className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 space-y-4"
      >
        <div>
          <h2 className="text-base font-semibold text-white">Puente académico local (ADR-0025)</h2>
          <p className="mt-1 text-xs text-slate-400">
            Dirección loopback en tu PC para servir cursos, tareas y notas sin subirlos a Neon.
          </p>
        </div>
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
        <div className="flex items-center gap-3">
          <button
            type="submit"
            className="rounded-lg bg-[#2563EB] px-4 py-2 text-xs font-medium text-white hover:bg-[#1D4ED8]"
          >
            Guardar dirección
          </button>
          {saved && <span className="text-xs text-emerald-300">Guardado en esta sesión.</span>}
        </div>
      </form>
    </div>
  );
}
