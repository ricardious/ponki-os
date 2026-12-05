import { type ReactNode, useState } from "react";
import {
  Activity,
  BookOpen,
  Bot,
  CalendarDays,
  CheckCircle2,
  Cpu,
  GraduationCap,
  LayoutDashboard,
  ListTodo,
  LogOut,
  Menu,
  Plug,
  RefreshCw,
  Settings,
  X,
} from "lucide-react";

export type NavSection =
  | "overview"
  | "approvals"
  | "agents"
  | "workers"
  | "activity"
  | "courses"
  | "tasks"
  | "calendar"
  | "knowledge"
  | "integrations"
  | "settings";

interface NavItem {
  id: NavSection;
  label: string;
  icon: typeof LayoutDashboard;
  group: "control" | "academic" | "system";
  badge?: number;
  localOnly?: boolean;
}

interface ShellProps {
  active: NavSection;
  onSelect: (section: NavSection) => void;
  apiOnline: boolean;
  dbOk: boolean;
  bridgeOnline: boolean;
  pendingApprovals: number;
  onRefresh: () => void;
  refreshing: boolean;
  onSignOut: () => void;
  children: ReactNode;
}

const SECTION_TITLES: Record<NavSection, string> = {
  overview: "Overview",
  approvals: "Aprobaciones",
  agents: "Agentes y trabajos",
  workers: "Workers",
  activity: "Actividad",
  courses: "Cursos",
  tasks: "Tareas",
  calendar: "Calendario",
  knowledge: "Conocimiento",
  integrations: "Integraciones",
  settings: "Ajustes",
};

export function Shell({
  active,
  onSelect,
  apiOnline,
  dbOk,
  bridgeOnline,
  pendingApprovals,
  onRefresh,
  refreshing,
  onSignOut,
  children,
}: ShellProps) {
  const [menuOpen, setMenuOpen] = useState(false);

  const items: NavItem[] = [
    { id: "overview", label: "Overview", icon: LayoutDashboard, group: "control" },
    {
      id: "approvals",
      label: "Aprobaciones",
      icon: CheckCircle2,
      group: "control",
      badge: pendingApprovals > 0 ? pendingApprovals : undefined,
    },
    { id: "agents", label: "Agentes y trabajos", icon: Bot, group: "control" },
    { id: "workers", label: "Workers", icon: Cpu, group: "control" },
    { id: "activity", label: "Actividad", icon: Activity, group: "control" },
    { id: "courses", label: "Cursos", icon: GraduationCap, group: "academic", localOnly: true },
    { id: "tasks", label: "Tareas", icon: ListTodo, group: "academic", localOnly: true },
    { id: "calendar", label: "Calendario", icon: CalendarDays, group: "academic", localOnly: true },
    { id: "knowledge", label: "Conocimiento", icon: BookOpen, group: "academic", localOnly: true },
    {
      id: "integrations",
      label: "Integraciones",
      icon: Plug,
      group: "system",
      localOnly: true,
    },
    { id: "settings", label: "Ajustes", icon: Settings, group: "system" },
  ];

  function renderGroup(group: NavItem["group"], title: string) {
    const groupItems = items.filter((item) => item.group === group);
    return (
      <div className="space-y-1">
        <p className="px-3 pb-1 text-xs font-medium text-slate-500">{title}</p>
        {groupItems.map((item) => {
          const Icon = item.icon;
          const isActive = item.id === active;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                onSelect(item.id);
                setMenuOpen(false);
              }}
              aria-current={isActive ? "page" : undefined}
              className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm transition-colors ${
                isActive
                  ? "bg-[#8B5CF6]/18 text-white ring-1 ring-inset ring-[#8B5CF6]/45"
                  : "text-slate-300 hover:bg-[#171A30] hover:text-white"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon
                  className={`h-4 w-4 ${isActive ? "text-[#38BDF8]" : "text-slate-400"}`}
                  aria-hidden="true"
                />
                <span>{item.label}</span>
              </span>
              {item.badge !== undefined ? (
                <span className="rounded-md bg-amber-400/20 px-1.5 py-0.5 text-xs font-medium text-amber-300">
                  {item.badge}
                </span>
              ) : item.localOnly ? (
                <span className="text-[11px] text-slate-500">PC</span>
              ) : null}
            </button>
          );
        })}
      </div>
    );
  }

  const sidebarContent = (
    <div className="flex h-full flex-col justify-between bg-[#0B0D1A] px-3 py-5">
      <div className="space-y-6">
        <div className="flex items-center justify-between px-3">
          <div>
            <span className="font-display text-lg font-semibold text-white">PonkiOS</span>
            <p className="text-xs text-slate-400">Control plane</p>
          </div>
          <button
            type="button"
            onClick={() => setMenuOpen(false)}
            className="rounded-md p-1 text-slate-400 hover:bg-[#171A30] hover:text-white lg:hidden"
            aria-label="Cerrar menú"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <nav aria-label="Navegación principal" className="space-y-5">
          {renderGroup("control", "Plano de control")}
          {renderGroup("academic", "Académico local")}
          {renderGroup("system", "Sistema")}
        </nav>
      </div>

      <div className="border-t border-[#232744] pt-4">
        <button
          type="button"
          onClick={onSignOut}
          className="flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-slate-400 transition-colors hover:bg-rose-500/10 hover:text-rose-200"
        >
          <LogOut className="h-4 w-4" aria-hidden="true" />
          Cerrar sesión
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#070812] text-[#E6E8F5]">
      <div className="h-[2px] w-full bg-gradient-to-r from-[#8B5CF6] via-[#2563EB] to-[#38BDF8]" />

      <div className="flex min-h-[calc(100vh-2px)]">
        <aside className="hidden w-60 shrink-0 border-r border-[#232744] lg:block">
          {sidebarContent}
        </aside>

        {menuOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden">
            <div
              className="fixed inset-0 bg-black/70"
              onClick={() => setMenuOpen(false)}
              aria-hidden="true"
            />
            <aside className="relative z-50 w-64 border-r border-[#232744]">{sidebarContent}</aside>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="sticky top-0 z-20 flex items-center justify-between border-b border-[#232744] bg-[#070812]/90 px-4 py-3.5 backdrop-blur sm:px-8">
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => setMenuOpen(true)}
                className="rounded-md border border-[#232744] p-1.5 text-slate-300 hover:bg-[#171A30] lg:hidden"
                aria-label="Abrir menú"
              >
                <Menu className="h-5 w-5" />
              </button>
              <h1 className="text-xl font-semibold text-white">{SECTION_TITLES[active]}</h1>
            </div>

            <div className="flex items-center gap-3">
              <div className="hidden items-center gap-2 rounded-md border border-[#232744] bg-[#0F1121] px-2.5 py-1 text-xs md:flex">
                <span
                  className={`h-2 w-2 rounded-full ${
                    bridgeOnline ? "bg-[#38BDF8]" : "bg-slate-600"
                  }`}
                />
                <span className="text-slate-300">
                  {bridgeOnline ? "Puente PC activo" : "Solo plano cloud"}
                </span>
              </div>

              <div className="hidden items-center gap-2 rounded-md border border-[#232744] bg-[#0F1121] px-2.5 py-1 text-xs sm:flex">
                <span
                  className={`h-2 w-2 rounded-full ${
                    apiOnline && dbOk ? "bg-emerald-400" : "bg-amber-400"
                  }`}
                />
                <span className="text-slate-300">
                  {apiOnline ? (dbOk ? "API y Neon activos" : "API activa, DB no disponible") : "Sin conexión"}
                </span>
              </div>

              <button
                type="button"
                onClick={onRefresh}
                disabled={refreshing}
                className="inline-flex items-center gap-1.5 rounded-lg border border-[#232744] bg-[#0F1121] px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:border-[#38BDF8]/50 hover:text-white disabled:opacity-60"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
                Actualizar
              </button>
            </div>
          </header>

          <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 sm:px-8">{children}</main>
        </div>
      </div>
    </div>
  );
}
