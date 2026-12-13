import { CheckCircle2, XCircle } from "lucide-react";

import type { LocalIntegrationsResponse } from "../api/local";
import { formatDateTime } from "../lib/format";

function StatusDot({ ok, label }: { ok: boolean; label: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 text-xs font-medium ${
        ok ? "text-emerald-300" : "text-amber-300"
      }`}
    >
      {ok ? <CheckCircle2 className="h-3.5 w-3.5" /> : <XCircle className="h-3.5 w-3.5" />}
      {label}
    </span>
  );
}

export function IntegrationsView({ data }: { data: LocalIntegrationsResponse }) {
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <section className="border border-line-strong/70 p-5 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">UEDi / Moodle</h2>
          <StatusDot
            ok={data.uedi.configured}
            label={data.uedi.configured ? "Sesión local activa" : "Sin sesión"}
          />
        </div>
        <p className="text-xs text-slate-400">
          Cursos sincronizados: {data.uedi.courses_count} / Avisos: {data.uedi.warnings_count}
        </p>
        <p className="text-xs text-slate-500">
          Última sincronización: {formatDateTime(data.uedi.snapshot_taken_at)}
        </p>
      </section>

      <section className="border border-line-strong/70 p-5 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">Telegram</h2>
          <StatusDot
            ok={data.telegram.configured}
            label={data.telegram.configured ? "Configurado" : "No configurado"}
          />
        </div>
        <p className="text-xs text-slate-400">
          {data.telegram.error ??
            "Alertas académicas, resumen diario, plan semanal y bot privado."}
        </p>
      </section>

      <section className="border border-line-strong/70 p-5 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">Google Drive y clases</h2>
          <StatusDot
            ok={data.drive_classes.rclone_configured}
            label={data.drive_classes.rclone_configured ? "rclone configurado" : "Sin rclone"}
          />
        </div>
        <p className="text-xs text-slate-400">
          Transcripciones guardadas: {data.drive_classes.saved_transcripts} / Fechas anunciadas:{" "}
          {data.drive_classes.announced_dates}
        </p>
      </section>

      <section className="border border-line-strong/70 p-5 space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-fg">Bóveda Obsidian</h2>
          <StatusDot
            ok={data.obsidian.vault_exists}
            label={data.obsidian.vault_exists ? "Carpeta encontrada" : "No existe aún"}
          />
        </div>
        <p className="break-all font-mono text-xs text-slate-400">{data.obsidian.vault_path}</p>
      </section>

      <section className="border border-line-strong/70 p-5 space-y-3 md:col-span-2">
        <h2 className="text-base font-semibold text-fg">Agentes locales aislados</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          {Object.entries(data.agents).map(([name, info]) => (
            <div
              key={name}
              className="flex items-center justify-between border border-line bg-sunken/70 px-4 py-3"
            >
              <div>
                <p className="font-mono text-sm font-medium text-fg">
                  {name}{info.primary && <span className="ml-2 text-xs text-emerald-300">Principal</span>}
                </p>
                {info.model && (
                  <p className="mt-1 break-all font-mono text-xs text-muted">
                    {info.model}{info.variant && ` · esfuerzo ${info.variant}`}
                  </p>
                )}
                {info.problem && <p className="mt-0.5 text-xs text-slate-400">{info.problem}</p>}
              </div>
              <StatusDot ok={info.ready} label={info.ready ? "Listo" : "No disponible"} />
            </div>
          ))}
        </div>
        {data.agents.antigravity && (
          <details className="text-sm text-muted">
            <summary className="cursor-pointer text-fg">Configurar Antigravity en esta PC</summary>
            <p className="my-2">Ejecuta estos comandos en la terminal del proyecto. Completa el acceso de Google solo en esa terminal.</p>
            <pre className="overflow-x-auto bg-sunken p-3 text-xs">{[
              "uv run ponki agent login antigravity",
              "uv run ponki agent antigravity models",
              "uv run ponki agent antigravity select --model ID_DEL_MODELO",
              "uv run ponki agent antigravity usage",
            ].join("\n")}</pre>
          </details>
        )}
      </section>
    </div>
  );
}
