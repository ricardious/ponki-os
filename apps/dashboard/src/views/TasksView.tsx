import { useState } from "react";

import type { LocalTasksResponse } from "../api/local";
import { formatDateTime } from "../lib/format";

type TaskFilter = "pending" | "all" | "class";

export function TasksView({ data }: { data: LocalTasksResponse }) {
  const [filter, setFilter] = useState<TaskFilter>("pending");

  const visible = data.tasks.filter((task) => {
    if (filter === "pending") return task.status !== "submitted";
    if (filter === "class") return task.source === "Clase";
    return true;
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1.5" role="tablist" aria-label="Filtrar tareas">
          {(
            [
              ["pending", "Pendientes"],
              ["class", "Anunciado en clase"],
              ["all", "Todas"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={filter === id}
              onClick={() => setFilter(id)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                filter === id
                  ? "bg-accent/[0.09] text-fg ring-1 ring-inset ring-accent/50"
                  : "bg-panel text-slate-400 hover:bg-raised hover:text-slate-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {data.deduplicated_notices.length > 0 && (
          <p className="text-xs text-slate-400">
            {data.deduplicated_notices.length} aviso(s) de clase unidos con UEDi (ADR-0023)
          </p>
        )}
      </div>

      <section className="overflow-x-auto border border-line-strong/70">
        {visible.length === 0 ? (
          <p className="p-6 text-sm text-slate-400">No hay tareas en este filtro.</p>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line text-xs text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Entrega</th>
                <th className="px-4 py-3 font-medium">Curso</th>
                <th className="px-4 py-3 font-medium">Actividad</th>
                <th className="px-4 py-3 font-medium">Origen</th>
                <th className="px-4 py-3 font-medium">Estado</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/80">
              {visible.map((task) => (
                <tr key={task.id} className="hover:bg-raised/50">
                  <td className="whitespace-nowrap px-4 py-3 text-xs">
                    <span className={task.overdue ? "font-medium text-rose-300" : "text-slate-200"}>
                      {formatDateTime(task.due)}
                    </span>
                    {!task.timed && <span className="ml-1 text-slate-500">(sin hora)</span>}
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-300">{task.course}</td>
                  <td className="px-4 py-3">
                    <p className="font-medium text-fg">{task.title}</p>
                    {task.quote && (
                      <p className="mt-0.5 text-xs text-slate-400">«{task.quote}»</p>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <span
                      className={`rounded-md border px-2 py-0.5 text-xs ${
                        task.source === "Clase"
                          ? "border-accent/40 bg-accent/[0.09] text-accent-soft"
                          : "border-live/30 bg-live/10 text-live-soft"
                      }`}
                    >
                      {task.source}
                    </span>
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-slate-300">{task.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
