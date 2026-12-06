import { useState } from "react";
import { BookOpen, ChevronDown, ChevronRight, GraduationCap } from "lucide-react";

import type { LocalCoursesResponse } from "../api/local";
import { formatDateTime } from "../lib/format";

export function CoursesView({ data }: { data: LocalCoursesResponse }) {
  const [expandedId, setExpandedId] = useState<number | null>(data.courses[0]?.id ?? null);

  if (data.courses.length === 0) {
    return (
      <div className="border border-line-strong/70 p-8 text-sm text-slate-400">
        No hay cursos sincronizados todavía. Ejecuta{" "}
        <code className="text-slate-200">uv run ponki academic sync</code> en tu PC.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <p className="text-xs text-slate-400">
        Instantánea local de UEDi: {formatDateTime(data.snapshot_taken_at)}
      </p>

      <div className="space-y-3">
        {data.courses.map((course) => {
          const isOpen = expandedId === course.id;
          const pct =
            course.knowledge.concepts_total > 0
              ? Math.round(
                  (course.knowledge.concepts_reviewed / course.knowledge.concepts_total) * 100,
                )
              : 0;
          return (
            <section
              key={course.id}
              className="overflow-hidden border border-line-strong/70"
            >
              <button
                type="button"
                onClick={() => setExpandedId(isOpen ? null : course.id)}
                className="flex w-full flex-wrap items-center justify-between gap-4 px-5 py-4 text-left hover:bg-raised/50"
              >
                <div className="flex items-center gap-3">
                  {isOpen ? (
                    <ChevronDown className="h-4 w-4 text-slate-400" />
                  ) : (
                    <ChevronRight className="h-4 w-4 text-slate-400" />
                  )}
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="rounded border border-accent/40 bg-accent/[0.09] px-1.5 py-0.5 font-mono text-xs text-accent-soft">
                        {course.prefix}
                      </span>
                      <h2 className="text-base font-semibold text-fg">{course.name}</h2>
                    </div>
                    <p className="mt-1 text-xs text-slate-400">
                      {course.assignments_pending} tarea(s) pendiente(s) / {course.materials_count}{" "}
                      archivos
                      {course.next_exam
                        ? ` / Próximo examen: ${course.next_exam.title} (${formatDateTime(course.next_exam.when)})`
                        : ""}
                    </p>
                  </div>
                </div>

                <div className="flex items-center gap-4 text-xs">
                  {course.knowledge.concepts_total > 0 && (
                    <div className="text-right">
                      <div className="flex items-center gap-1.5 text-slate-300">
                        <BookOpen className="h-3.5 w-3.5 text-live" />
                        {course.knowledge.concepts_reviewed}/{course.knowledge.concepts_total}{" "}
                        conceptos revisados ({pct}%)
                      </div>
                      <div
                        className="ml-auto mt-1.5 h-1 w-40 overflow-hidden rounded-full bg-line"
                        aria-hidden="true"
                      >
                        <div className="h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
                      </div>
                      {course.knowledge.concepts_unverified > 0 && (
                        <p className="text-amber-300">
                          {course.knowledge.concepts_unverified} con citas sin verificar
                        </p>
                      )}
                    </div>
                  )}
                </div>
              </button>

              {isOpen && (
                <div className="border-t border-line bg-sunken px-5 py-4 space-y-4">
                  {course.grades.length === 0 ? (
                    <p className="text-xs text-slate-500">Sin calificaciones registradas.</p>
                  ) : (
                    <div>
                      <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-slate-300">
                        <GraduationCap className="h-3.5 w-3.5 text-accent" />
                        Calificaciones en UEDi
                      </div>
                      <div className="overflow-x-auto rounded-lg border border-line">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-line bg-panel text-slate-400">
                            <tr>
                              <th className="px-3 py-2 font-medium">Elemento</th>
                              <th className="px-3 py-2 font-medium">Nota</th>
                              <th className="px-3 py-2 font-medium">Máximo</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-line/80">
                            {course.grades.map((grade) => (
                              <tr key={grade.id}>
                                <td className="px-3 py-2 text-slate-200">{grade.name}</td>
                                <td className="px-3 py-2 font-mono text-fg">{grade.grade}</td>
                                <td className="px-3 py-2 font-mono text-slate-400">
                                  {grade.maximum ?? "—"}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
