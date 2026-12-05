import { CalendarDays, Target } from "lucide-react";

import type { LocalCalendarResponse } from "../api/local";
import { formatDateTime } from "../lib/format";

export function CalendarView({ data }: { data: LocalCalendarResponse }) {
  const { weekly_plan: plan } = data;

  return (
    <div className="grid gap-6 lg:grid-cols-[1.15fr_0.95fr]">
      <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
        <div className="flex items-center justify-between border-b border-[#232744] px-5 py-3.5">
          <div className="flex items-center gap-2">
            <CalendarDays className="h-4 w-4 text-[#38BDF8]" />
            <h2 className="text-base font-semibold text-white">
              Plan de estudio semanal ({plan.start} a {plan.end})
            </h2>
          </div>
        </div>

        <div className="p-5 space-y-5">
          {plan.is_empty ? (
            <p className="text-sm text-slate-400">
              Semana libre: sin entregas ni exámenes próximos y sin repasos pendientes.
            </p>
          ) : (
            <>
              {plan.schedule.length > 0 && (
                <div className="space-y-3">
                  {plan.schedule.map((block) => (
                    <div
                      key={block.day}
                      className="rounded-lg border border-[#232744] bg-[#070812] p-3.5"
                    >
                      <p className="font-mono text-xs font-medium text-[#38BDF8]">{block.day}</p>
                      <ul className="mt-1.5 space-y-1 text-sm text-slate-200">
                        {block.items.map((item) => (
                          <li key={item}>{item}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              )}

              <details className="rounded-lg border border-[#232744] bg-[#070812] p-3.5">
                <summary className="cursor-pointer text-xs font-medium text-slate-300">
                  Ver texto completo para Telegram
                </summary>
                <pre className="mt-3 whitespace-pre-wrap font-sans text-xs leading-relaxed text-slate-300">
                  {plan.text}
                </pre>
              </details>
            </>
          )}
        </div>
      </section>

      <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
        <div className="flex items-center gap-2 border-b border-[#232744] px-5 py-3.5">
          <Target className="h-4 w-4 text-[#8B5CF6]" />
          <h2 className="text-base font-semibold text-white">
            Próximas fechas ({data.events.length})
          </h2>
        </div>

        {data.events.length === 0 ? (
          <p className="p-5 text-sm text-slate-400">Sin actividades próximas registradas.</p>
        ) : (
          <ul className="divide-y divide-[#232744]">
            {data.events.map((event) => (
              <li key={event.id} className="px-5 py-3.5">
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`rounded-md border px-2 py-0.5 text-xs font-medium ${
                      event.is_exam
                        ? "border-amber-400/35 bg-amber-400/10 text-amber-300"
                        : "border-[#232744] bg-[#070812] text-slate-300"
                    }`}
                  >
                    {event.kind}
                  </span>
                  <span className="font-mono text-xs text-slate-400">
                    {formatDateTime(event.when)}
                  </span>
                </div>
                <p className="mt-1.5 text-sm font-medium text-white">{event.title}</p>
                <p className="mt-0.5 text-xs text-slate-400">
                  {event.course} ({event.source})
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
