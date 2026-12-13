import { type FormEvent, useState } from "react";
import { Lock, Plug, Terminal } from "lucide-react";

import { ApiClientError, normalizeBaseUrl } from "../api/client";
import { createLocalBridgeClient } from "../api/local";
import type { NavSection } from "../components/Shell";

interface LocalInfo {
  title: string;
  description: string;
  commands: string[];
}

const INFO: Record<string, LocalInfo> = {
  courses: {
    title: "Cursos y calificaciones de UEDi",
    description:
      "Los cursos, calificaciones y materiales sincronizados de Moodle se guardan exclusivamente en tu PC (ADR-0011) y nunca se envían a Neon.",
    commands: ["uv run ponki dashboard serve", "uv run ponki dashboard token"],
  },
  tasks: {
    title: "Tareas y entregas pendientes",
    description:
      "Las tareas de UEDi y las fechas anunciadas en clase deduplicadas viven en los archivos locales del worker. Las entregas siempre se confirman desde tu PC (ADR-0012).",
    commands: ["uv run ponki dashboard serve", "uv run ponki academic tasks"],
  },
  calendar: {
    title: "Calendario y plan de estudio semanal",
    description:
      "Combina el tablero de UEDi, las fechas anunciadas en clase y tu agenda semanal de estudio generada localmente (ADR-0020, ADR-0023).",
    commands: ["uv run ponki dashboard serve", "uv run ponki notes plan"],
  },
  knowledge: {
    title: "Base de conocimiento en Obsidian",
    description:
      "Los mapas ordenados por prerrequisitos, citas verificadas y huecos de repaso se leen directamente de tu bóveda local (ADR-0013, ADR-0022).",
    commands: ["uv run ponki dashboard serve", "uv run ponki notes status"],
  },
  integrations: {
    title: "Integraciones locales (UEDi, Telegram, Drive y agentes)",
    description:
      "Las sesiones y tokens de UEDi, Telegram, rclone y los agentes aislados residen en ~/.config/ponki/ con permisos 0600 y nunca salen hacia la API cloud.",
    commands: ["uv run ponki dashboard serve", "uv run ponki agent status"],
  },
  practice: {
    title: "Prácticas nocturnas de cuestionarios",
    description:
      "Contesta tú mismo las mismas preguntas e imágenes de tus cuestionarios guardados en la PC, con las respuestas ocultas hasta que entregues tu intento.",
    commands: ["uv run ponki dashboard serve", "uv run ponki quiz practice list"],
  },
};

export function LocalBridgeView({
  section,
  bridgeUrl,
  bridgeToken,
  bridgeError,
  onConnectBridge,
}: {
  section: NavSection;
  bridgeUrl: string;
  bridgeToken: string;
  bridgeError: string | null;
  onConnectBridge: (url: string, token: string) => void;
}) {
  const details = INFO[section] ?? INFO.courses;
  const [url, setUrl] = useState(bridgeUrl);
  const [token, setToken] = useState(bridgeToken);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState<string | null>(bridgeError);

  async function handleConnect(event: FormEvent) {
    event.preventDefault();
    const cleanedUrl = normalizeBaseUrl(url);
    const cleanedToken = token.trim();
    if (!cleanedUrl || !cleanedToken) {
      setError("Indica la URL local y el token obtenido con `ponki dashboard token`.");
      return;
    }
    setTesting(true);
    setError(null);
    try {
      await createLocalBridgeClient(cleanedUrl, cleanedToken).health();
      onConnectBridge(cleanedUrl, cleanedToken);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "No se pudo conectar con el puente local.",
      );
    } finally {
      setTesting(false);
    }
  }

  return (
    <section className="border border-line-strong/70 p-6 sm:p-8 space-y-6">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-live/35 bg-live/10 text-live">
          <Lock className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-lg font-semibold text-fg">{details.title}</h2>
          <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-slate-300">
            {details.description}
          </p>
        </div>
      </div>

      <form
        onSubmit={handleConnect}
        className="border border-line bg-sunken/70 p-4 space-y-4"
      >
        <div className="flex items-center gap-2 text-xs font-medium text-accent-soft">
          <Plug className="h-3.5 w-3.5 text-live" />
          Conectar puente local de solo lectura (ADR-0025)
        </div>
        <p className="text-xs leading-relaxed text-slate-400">
          PonkiOS nunca muestra datos simulados como reales. Inicia el puente en tu PC y pega su
          token para cargar tus datos académicos directamente desde 127.0.0.1.
        </p>

        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label htmlFor="local-url" className="block text-xs font-medium text-slate-300">
              URL del puente local
            </label>
            <input
              id="local-url"
              type="text"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              className="mt-1 w-full rounded-lg border border-line bg-panel px-3 py-2 font-mono text-xs text-fg focus:border-live focus:outline-none"
            />
          </div>
          <div>
            <label htmlFor="local-token" className="block text-xs font-medium text-slate-300">
              Token local (`ponki dashboard token`)
            </label>
            <input
              id="local-token"
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="off"
              placeholder="Pega el token local"
              className="mt-1 w-full rounded-lg border border-line bg-panel px-3 py-2 font-mono text-xs text-fg focus:border-accent focus:outline-none"
            />
          </div>
        </div>

        {(error || bridgeError) && (
          <p role="alert" className="text-xs text-rose-300">
            {error ?? bridgeError}
          </p>
        )}

        <button
          type="submit"
          disabled={testing}
          className="rounded-lg bg-accent px-4 py-2 text-xs text-ink font-semibold hover:bg-accent-strong disabled:opacity-60"
        >
          {testing ? "Comprobando puente..." : "Conectar puente local"}
        </button>
      </form>

      <div className="space-y-2">
        <div className="flex items-center gap-2 text-xs font-medium text-slate-300">
          <Terminal className="h-3.5 w-3.5 text-accent" />
          Comandos en tu PC
        </div>
        <ul className="space-y-1.5">
          {details.commands.map((cmd) => (
            <li
              key={cmd}
              className="rounded-md border border-line bg-sunken px-3 py-2 font-mono text-xs text-slate-200"
            >
              {cmd}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
