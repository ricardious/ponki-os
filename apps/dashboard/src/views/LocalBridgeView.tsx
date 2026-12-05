import { Lock, Terminal } from "lucide-react";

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
    commands: ["uv run ponki academic courses", "uv run ponki academic grades <ID>"],
  },
  tasks: {
    title: "Tareas y entregas pendientes",
    description:
      "Las tareas de UEDi y las fechas anunciadas en clase deduplicadas viven en los archivos locales del worker. Las entregas siempre se confirman desde tu PC (ADR-0012).",
    commands: [
      "uv run ponki academic tasks",
      "uv run ponki classes announced",
      "uv run ponki academic submit <ID> archivo --check",
    ],
  },
  calendar: {
    title: "Calendario y plan de estudio semanal",
    description:
      "Combina el tablero de UEDi, las fechas anunciadas en clase y tu agenda semanal de estudio generada localmente (ADR-0020, ADR-0023).",
    commands: ["uv run ponki academic upcoming", "uv run ponki notes plan"],
  },
  knowledge: {
    title: "Base de conocimiento en Obsidian",
    description:
      "Los mapas ordenados por prerrequisitos, citas verificadas y huecos de repaso se leen directamente de tu bóveda local (ADR-0013, ADR-0022).",
    commands: ["uv run ponki notes status", "uv run ponki notes map <ID> --check"],
  },
  integrations: {
    title: "Integraciones locales (UEDi, Telegram, Drive, OpenCode)",
    description:
      "Las sesiones y tokens de UEDi, Telegram, rclone y los agentes aislados residen en ~/.config/ponki/ con permisos 0600 y nunca salen hacia la API cloud.",
    commands: ["uv run ponki agent status", "uv run ponki academic alerts --dry-run"],
  },
};

export function LocalBridgeView({
  section,
  bridgeUrl,
}: {
  section: NavSection;
  bridgeUrl: string;
}) {
  const details = INFO[section] ?? INFO.courses;

  return (
    <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-6 sm:p-8 space-y-6">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-[#38BDF8]/35 bg-[#38BDF8]/10 text-[#38BDF8]">
          <Lock className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-lg font-semibold text-white">{details.title}</h2>
          <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-slate-300">
            {details.description}
          </p>
        </div>
      </div>

      <div className="rounded-lg border border-[#232744] bg-[#070812] p-4 space-y-2">
        <p className="text-xs font-medium text-[#C4B5FD]">
          Puente local pendiente de conexión ({bridgeUrl})
        </p>
        <p className="text-xs leading-relaxed text-slate-400">
          PonkiOS nunca muestra datos simulados como reales. Esta vista se conectará en vivo al
          puente de solo lectura <code className="text-slate-300">ponki dashboard</code> en{" "}
          <code className="text-slate-300">127.0.0.1</code> (ADR-0025, Entrega 2).
        </p>
      </div>

      <div className="space-y-2">
        <div className="flex items-center gap-2 text-xs font-medium text-slate-300">
          <Terminal className="h-3.5 w-3.5 text-[#8B5CF6]" />
          Disponible ahora mismo en tu PC
        </div>
        <ul className="space-y-1.5">
          {details.commands.map((cmd) => (
            <li
              key={cmd}
              className="rounded-md border border-[#232744] bg-[#070812] px-3 py-2 font-mono text-xs text-slate-200"
            >
              {cmd}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
