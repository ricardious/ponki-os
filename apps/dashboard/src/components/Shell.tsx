import { type ReactNode, useCallback, useEffect, useState } from "react";
import { LogOut, RefreshCw, Settings } from "lucide-react";

import { CommandPalette, type PaletteCommand } from "./CommandPalette";

export type NavSection =
  | "overview"
  | "approvals"
  | "agents"
  | "quizzes"
  | "practice"
  | "workers"
  | "activity"
  | "courses"
  | "tasks"
  | "calendar"
  | "knowledge"
  | "integrations"
  | "settings";

interface WindowDef {
  id: NavSection;
  /** Accessible, human name (also used by the command palette). */
  label: string;
  /** Short tmux-style window name. */
  short: string;
  localOnly?: boolean;
}

/** Windows 0-9 map to the number keys; settings lives on its own key. */
export const WINDOWS: WindowDef[] = [
  { id: "overview", label: "Resumen", short: "resumen" },
  { id: "approvals", label: "Aprobaciones", short: "aprobar" },
  { id: "agents", label: "Agentes y trabajos", short: "agentes" },
  { id: "workers", label: "Workers", short: "workers" },
  { id: "activity", label: "Actividad", short: "actividad" },
  { id: "courses", label: "Cursos", short: "cursos", localOnly: true },
  { id: "tasks", label: "Tareas", short: "tareas", localOnly: true },
  { id: "calendar", label: "Calendario", short: "calendario", localOnly: true },
  { id: "knowledge", label: "Conocimiento", short: "notas", localOnly: true },
  { id: "integrations", label: "Integraciones", short: "integra", localOnly: true },
];

export const SECTION_LABEL: Record<NavSection, string> = {
  ...(Object.fromEntries(WINDOWS.map((w) => [w.id, w.label])) as Record<NavSection, string>),
  quizzes: "Cuestionarios",
  practice: "Prácticas",
  settings: "Ajustes",
};

interface ShellProps {
  active: NavSection;
  onSelect: (section: NavSection) => void;
  apiOnline: boolean;
  dbOk: boolean;
  bridgeOnline: boolean;
  pendingApprovals: number;
  pendingPractices?: number;
  onRefresh: () => void;
  refreshing: boolean;
  onSignOut: () => void;
  children: ReactNode;
}

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
}

export function Shell({
  active,
  onSelect,
  apiOnline,
  dbOk,
  bridgeOnline,
  pendingApprovals,
  pendingPractices = 0,
  onRefresh,
  refreshing,
  onSignOut,
  children,
}: ShellProps) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [clock, setClock] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setClock(new Date()), 15_000);
    return () => window.clearInterval(timer);
  }, []);

  const handleKey = useCallback(
    (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      if (paletteOpen || event.metaKey || event.ctrlKey || event.altKey) return;
      if (isTypingTarget(event.target)) return;
      if (event.key === ":") {
        event.preventDefault();
        setPaletteOpen(true);
        return;
      }
      if (/^[0-9]$/.test(event.key)) {
        const target = WINDOWS[Number(event.key)];
        if (target) onSelect(target.id);
        return;
      }
      if (event.key.toLowerCase() === "q") {
        onSelect("quizzes");
        return;
      }
      if (event.key.toLowerCase() === "p") {
        onSelect("practice");
        return;
      }
      if (event.key === ",") onSelect("settings");
    },
    [onSelect, paletteOpen],
  );

  useEffect(() => {
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [handleKey]);

  const commands: PaletteCommand[] = [
    ...WINDOWS.map((w, index) => ({
      id: `go-${w.id}`,
      label: `Ir a ${w.label.toLowerCase()}`,
      hint: String(index),
      run: () => onSelect(w.id),
    })),
    { id: "go-quizzes", label: "Ir a cuestionarios", hint: "q", run: () => onSelect("quizzes") },
    { id: "go-practice", label: "Ir a prácticas", hint: "p", run: () => onSelect("practice") },
    { id: "go-settings", label: "Ir a ajustes", hint: ",", run: () => onSelect("settings") },
    {
      id: "bridge",
      label: bridgeOnline ? "Puente local: ver conexión" : "Conectar el puente local",
      run: () => onSelect("settings"),
    },
    { id: "refresh", label: "Actualizar datos", run: onRefresh },
    { id: "signout", label: "Cerrar sesión", run: onSignOut },
  ];

  const cloudOk = apiOnline && dbOk;
  const time = new Intl.DateTimeFormat("es-GT", { hour: "2-digit", minute: "2-digit", hour12: false }).format(
    clock,
  );
  const date = new Intl.DateTimeFormat("es-GT", {
    weekday: "short",
    day: "numeric",
    month: "short",
  }).format(clock);

  return (
    <div className="flex min-h-screen flex-col bg-ink font-mono text-fg">
      {/* Window bar */}
      <header className="sticky top-0 z-30 flex h-10 items-stretch border-b border-line bg-sunken text-[12.5px]">
        <div className="flex shrink-0 items-center gap-2 border-r border-line bg-accent px-3 font-semibold text-ink">
          <BrandMark tile={false} className="h-5 w-5" />
          <span>PonkiOS</span>
        </div>

        <nav
          aria-label="Ventanas"
          className="flex min-w-0 flex-1 items-stretch overflow-x-auto [scrollbar-width:none]"
        >
          {WINDOWS.map((w, index) => {
            const isActive = w.id === active;
            const badge = w.id === "approvals" && pendingApprovals > 0 ? pendingApprovals : null;
            return (
              <button
                key={w.id}
                type="button"
                onClick={() => onSelect(w.id)}
                aria-label={badge ? `${w.label} (${badge} pendientes)` : w.label}
                aria-current={isActive ? "page" : undefined}
                className={`flex shrink-0 items-center gap-0.5 whitespace-nowrap px-2.5 transition-colors ${
                  isActive
                    ? "bg-raised text-accent"
                    : "text-muted hover:bg-raised/60 hover:text-fg"
                }`}
              >
                <span className={isActive ? "text-accent" : "text-faint"}>{index}:</span>
                <span>{w.short}</span>
                {isActive && <span className="text-accent">*</span>}
                {badge !== null && (
                  <span className="ml-1 bg-accent px-1 text-[11px] font-semibold leading-4 text-ink">
                    {badge}
                  </span>
                )}
                {w.localOnly && !bridgeOnline && (
                  <span className="ml-0.5 text-faint" title="Requiere el puente local de tu PC">
                    ·
                  </span>
                )}
              </button>
            );
          })}
          <button
            type="button"
            onClick={() => onSelect("quizzes")}
            aria-label="Cuestionarios"
            aria-current={active === "quizzes" ? "page" : undefined}
            className={`flex shrink-0 items-center gap-0.5 whitespace-nowrap px-2.5 transition-colors ${
              active === "quizzes"
                ? "bg-raised text-accent"
                : "text-muted hover:bg-raised/60 hover:text-fg"
            }`}
          >
            <span className={active === "quizzes" ? "text-accent" : "text-faint"}>q:</span>
            <span>quizzes</span>
            {active === "quizzes" && <span className="text-accent">*</span>}
          </button>
          <button
            type="button"
            onClick={() => onSelect("practice")}
            aria-label={
              pendingPractices > 0 ? `Prácticas (${pendingPractices} pendientes)` : "Prácticas"
            }
            aria-current={active === "practice" ? "page" : undefined}
            className={`flex shrink-0 items-center gap-0.5 whitespace-nowrap px-2.5 transition-colors ${
              active === "practice"
                ? "bg-raised text-accent"
                : "text-muted hover:bg-raised/60 hover:text-fg"
            }`}
          >
            <span className={active === "practice" ? "text-accent" : "text-faint"}>p:</span>
            <span>practica</span>
            {active === "practice" && <span className="text-accent">*</span>}
            {pendingPractices > 0 && (
              <span className="ml-1 bg-amber-400 px-1 text-[11px] font-semibold leading-4 text-ink">
                {pendingPractices}
              </span>
            )}
            {!bridgeOnline && (
              <span className="ml-0.5 text-faint" title="Requiere el puente local de tu PC">
                ·
              </span>
            )}
          </button>
        </nav>

        <button
          type="button"
          onClick={() => onSelect("settings")}
          aria-label="Ajustes"
          aria-current={active === "settings" ? "page" : undefined}
          className={`flex shrink-0 items-center gap-1.5 border-l border-line px-3 transition-colors ${
            active === "settings" ? "bg-raised text-accent" : "text-muted hover:text-fg"
          }`}
        >
          <Settings className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden sm:inline">ajustes</span>
        </button>
      </header>

      {/* Active window */}
      <main className="flex-1 px-3 pb-16 pt-6 sm:px-6">
        <div className="mx-auto w-full max-w-7xl">
          <div className="mb-5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-[15px] font-semibold text-fg">
              <span className="text-faint">~/</span>
              {SECTION_LABEL[active].toLowerCase()}
              <span
                className="ml-1 inline-block h-[1.05em] w-[0.55em] translate-y-[0.15em] animate-cursor bg-accent"
                aria-hidden="true"
              />
            </h1>
            <p className="hidden text-[11px] text-faint sm:block">
              teclas 0-9 cambian de ventana, <kbd className="text-muted">:</kbd> o{" "}
              <kbd className="text-muted">Ctrl K</kbd> abre comandos
            </p>
          </div>
          <div className="text-[13px]">{children}</div>
        </div>
      </main>

      {/* Status line */}
      <footer className="fixed inset-x-0 bottom-0 z-30 flex h-8 items-stretch border-t border-line bg-sunken text-[11.5px]">
        <StatusSegment
          label="nube"
          state={cloudOk ? "ok" : apiOnline ? "warn" : "off"}
          title={apiOnline ? (dbOk ? "API y Neon activos" : "Neon no responde") : "Sin conexión"}
        />
        <StatusSegment
          label="pc"
          state={bridgeOnline ? "ok" : "off"}
          title={bridgeOnline ? "Puente local activo" : "Puente local apagado"}
        />
        {pendingApprovals > 0 && (
          <button
            type="button"
            onClick={() => onSelect("approvals")}
            aria-label={`${pendingApprovals} por aprobar`}
            className="flex items-center whitespace-nowrap bg-accent px-3 font-semibold text-ink hover:bg-accent-strong"
          >
            {pendingApprovals}
            <span className="hidden sm:inline">&nbsp;por aprobar</span>
            <span className="sm:hidden">&nbsp;◆</span>
          </button>
        )}
        {pendingPractices > 0 && (
          <button
            type="button"
            onClick={() => onSelect("practice")}
            aria-label={`${pendingPractices} prácticas pendientes`}
            className="flex items-center whitespace-nowrap border-r border-line bg-amber-400/15 px-3 font-semibold text-amber-200 hover:bg-amber-400/25"
          >
            {pendingPractices}
            <span className="hidden sm:inline">&nbsp;por practicar</span>
          </button>
        )}

        <div className="flex-1" />

        <button
          type="button"
          onClick={() => setPaletteOpen(true)}
          className="hidden items-center gap-1.5 px-3 text-muted hover:text-fg sm:flex"
        >
          <kbd className="border border-line-strong px-1 text-[10.5px] text-fg">Ctrl K</kbd>
          comandos
        </button>
        <button
          type="button"
          onClick={onRefresh}
          disabled={refreshing}
          aria-label="Actualizar"
          className="flex items-center border-l border-line px-3 text-muted hover:text-fg disabled:opacity-60"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
        </button>
        <button
          type="button"
          onClick={onSignOut}
          aria-label="Cerrar sesión"
          className="flex items-center gap-1.5 border-l border-line px-3 text-muted hover:bg-rose-500/10 hover:text-rose-300"
        >
          <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden sm:inline" aria-hidden="true">
            salir
          </span>
        </button>
        <div className="flex items-center gap-2 whitespace-nowrap border-l border-line bg-raised px-3 text-fg">
          <span className="hidden text-muted md:inline">{date}</span>
          <span className="tabular-nums">{time}</span>
        </div>
      </footer>

      {paletteOpen && (
        <CommandPalette commands={commands} onClose={() => setPaletteOpen(false)} />
      )}
    </div>
  );
}

function StatusSegment({
  label,
  state,
  title,
}: {
  label: string;
  state: "ok" | "warn" | "off";
  title: string;
}) {
  const dot =
    state === "ok"
      ? "bg-live text-live animate-pulse-live"
      : state === "warn"
        ? "bg-amber-400"
        : "bg-slate-600";
  return (
    <div className="flex items-center gap-1.5 border-r border-line px-3 text-muted" title={title}>
      <span className={`h-1.5 w-1.5 rounded-full ${dot}`} aria-hidden="true" />
      <span>{label}</span>
      <span className="sr-only">: {title}</span>
    </div>
  );
}

export function BrandMark({
  className = "h-6 w-6",
  tile = true,
}: {
  className?: string;
  /** With a tile the mark sits on red; without, it is drawn in ink on a red surface. */
  tile?: boolean;
}) {
  // Two linked nodes: the cloud control plane and the owner's PC.
  const ink = "var(--color-ink)";
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true">
      {tile && <rect width="24" height="24" rx="5" fill="var(--color-accent)" />}
      <circle cx="8.5" cy="12" r="3.25" fill={ink} />
      <circle cx="15.5" cy="12" r="3.25" fill="none" stroke={ink} strokeWidth="2" />
    </svg>
  );
}

export function Wordmark({ className = "text-[16px]" }: { className?: string }) {
  return <span className={`font-mono font-semibold tracking-tight text-fg ${className}`}>PonkiOS</span>;
}
