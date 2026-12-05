import { useState } from "react";
import { AlertTriangle, BookOpen, FileText } from "lucide-react";

import type { LocalKnowledgeResponse } from "../api/local";

export function KnowledgeView({ data }: { data: LocalKnowledgeResponse }) {
  const [selectedCourseId, setSelectedCourseId] = useState<number | null>(
    data.courses[0]?.course_id ?? null,
  );

  if (data.courses.length === 0) {
    return (
      <div className="rounded-xl border border-[#232744] bg-[#0F1121] p-8 space-y-2">
        <h2 className="text-base font-semibold text-white">Sin notas en la bóveda todavía</h2>
        <p className="text-sm text-slate-400">
          Bóveda configurada: <code className="text-slate-200">{data.vault}</code>. Genera tus
          primeras notas con <code className="text-slate-200">uv run ponki notes build</code> o{" "}
          <code className="text-slate-200">ponki notes class</code>.
        </p>
      </div>
    );
  }

  const course =
    data.courses.find((item) => item.course_id === selectedCourseId) ?? data.courses[0];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Seleccionar curso">
          {data.courses.map((item) => {
            const active = item.course_id === course.course_id;
            return (
              <button
                key={item.course_id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setSelectedCourseId(item.course_id)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "bg-[#8B5CF6]/20 text-white ring-1 ring-inset ring-[#8B5CF6]/50"
                    : "bg-[#0F1121] text-slate-400 hover:bg-[#171A30] hover:text-slate-200"
                }`}
              >
                {item.prefix}: {item.course_name}
              </button>
            );
          })}
        </div>
        <p className="font-mono text-xs text-slate-500">{data.vault}</p>
      </div>

      <div className="grid gap-6 lg:grid-cols-[1.35fr_0.85fr]">
        <section className="rounded-xl border border-[#232744] bg-[#0F1121]">
          <div className="flex items-center justify-between border-b border-[#232744] px-5 py-3.5">
            <div className="flex items-center gap-2">
              <BookOpen className="h-4 w-4 text-[#38BDF8]" />
              <h2 className="text-base font-semibold text-white">
                Conceptos en orden de estudio ({course.concepts.length})
              </h2>
            </div>
            <span className="text-xs text-slate-400">
              {course.gaps.reviewed_concepts.length}/{course.concepts.length} revisados
            </span>
          </div>

          <ol className="divide-y divide-[#232744]">
            {course.concepts.map((concept, index) => (
              <li key={concept.title} className="px-5 py-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <span className="font-mono text-xs text-slate-500">{index + 1}.</span>
                    <span className="text-sm font-medium text-white">{concept.name}</span>
                  </div>
                  <div className="flex items-center gap-1.5 text-xs">
                    {concept.verificacion === "sin-verificar" && (
                      <span className="rounded border border-amber-400/35 bg-amber-400/10 px-1.5 py-0.5 text-amber-300">
                        Sin verificar
                      </span>
                    )}
                    <span
                      className={`rounded border px-1.5 py-0.5 ${
                        concept.estado === "revisada" || concept.estado === "propia"
                          ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-300"
                          : "border-[#232744] bg-[#070812] text-slate-400"
                      }`}
                    >
                      {concept.estado}
                    </span>
                  </div>
                </div>
                {(concept.requires.length > 0 || concept.sources.length > 0) && (
                  <p className="mt-1 text-xs text-slate-400">
                    {concept.requires.length > 0
                      ? `Requiere: ${concept.requires
                          .map((r) => r.replace(`${course.prefix} - `, ""))
                          .join(", ")}`
                      : ""}
                    {concept.requires.length > 0 && concept.sources.length > 0 ? " / " : ""}
                    {concept.sources.length > 0
                      ? `Fuentes: ${concept.sources
                          .map((s) => s.replace(`${course.prefix} - Fuente - `, ""))
                          .join(", ")}`
                      : ""}
                  </p>
                )}
              </li>
            ))}
          </ol>
        </section>

        <div className="space-y-6">
          <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-5 space-y-3">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-4 w-4 text-amber-300" />
              <h2 className="text-base font-semibold text-white">Qué falta repasar</h2>
            </div>

            {!course.gaps.needs_attention ? (
              <p className="text-sm text-emerald-300">Todo revisado y cubierto por ahora.</p>
            ) : (
              <ul className="space-y-2 text-xs text-slate-300">
                {course.gaps.unverified_concepts.length > 0 && (
                  <li className="text-amber-200">
                    Citas sin verificar ({course.gaps.unverified_concepts.length}):{" "}
                    {course.gaps.unverified_concepts.join(", ")}
                  </li>
                )}
                {course.gaps.draft_concepts.length > 0 && (
                  <li>
                    Borradores sin revisar ({course.gaps.draft_concepts.length}):{" "}
                    {course.gaps.draft_concepts.join(", ")}
                  </li>
                )}
                {course.gaps.unpracticed_concepts.length > 0 && (
                  <li>
                    Sin ejercicios ni preguntas ({course.gaps.unpracticed_concepts.length}):{" "}
                    {course.gaps.unpracticed_concepts.join(", ")}
                  </li>
                )}
                {course.gaps.missing_prerequisites.length > 0 && (
                  <li>
                    Prerrequisitos sin nota:{" "}
                    {course.gaps.missing_prerequisites.map((m) => m.name).join(", ")}
                  </li>
                )}
                {course.gaps.proposals.length > 0 && (
                  <li>Propuestas pendientes en Propuestas/: {course.gaps.proposals.length}</li>
                )}
              </ul>
            )}

            <p className="border-t border-[#232744] pt-3 text-xs text-slate-500">
              {course.gaps.exercises_count} ejercicios / {course.gaps.questions_count} preguntas
            </p>
          </section>

          <section className="rounded-xl border border-[#232744] bg-[#0F1121] p-5 space-y-3">
            <div className="flex items-center gap-2">
              <FileText className="h-4 w-4 text-[#8B5CF6]" />
              <h2 className="text-base font-semibold text-white">
                Fuentes ({course.sources.length})
              </h2>
            </div>
            <ul className="space-y-1.5 text-xs">
              {course.sources.map((src) => (
                <li key={src.title} className="flex items-center justify-between gap-2 text-slate-300">
                  <span className="truncate">{src.archivo}</span>
                  <span className="shrink-0 font-mono text-slate-500">
                    {src.kind === "clase" ? "Clase" : "PDF"} ({src.detail})
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      </div>
    </div>
  );
}
