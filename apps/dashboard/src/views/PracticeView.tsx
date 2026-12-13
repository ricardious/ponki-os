import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  Image as ImageIcon,
  RotateCcw,
  Save,
  Send,
  XCircle,
} from "lucide-react";

import type {
  LocalBridgeClient,
  LocalPracticeAnswer,
  LocalPracticeAttempt,
  LocalPracticeBlock,
  LocalPracticeFeedback,
  LocalPracticeListResponse,
  LocalPracticeQuestion,
  LocalPracticeWorksheet,
} from "../api/local";
import { formatDateTime } from "../lib/format";

type PracticeFilter = "pending" | "completed" | "all";
type DetailMode = "solve" | "review";

function emptyAnswer(): LocalPracticeAnswer {
  return { selected: [], answer_text: null, answer_fields: {} };
}

function isAnswered(ans: LocalPracticeAnswer | undefined): boolean {
  if (!ans) return false;
  if (ans.selected.length > 0) return true;
  if (ans.answer_text && ans.answer_text.trim().length > 0) return true;
  return Object.values(ans.answer_fields).some((v) => v.trim().length > 0);
}

function BlocksView({ blocks }: { blocks: LocalPracticeBlock[] }) {
  return (
    <div className="space-y-2">
      {blocks.map((block, idx) => {
        if (block.type === "image") {
          if (!block.image_data_uri) {
            return (
              <p key={idx} className="text-xs italic text-slate-500">
                [Imagen no disponible en caché local]
              </p>
            );
          }
          return (
            <img
              key={idx}
              src={block.image_data_uri}
              alt={`Imagen de pregunta ${idx + 1}`}
              className="max-h-80 rounded border border-line bg-ink object-contain"
            />
          );
        }
        if (block.type === "latex") {
          return (
            <pre
              key={idx}
              className="overflow-x-auto rounded border border-line bg-ink px-3 py-2 text-xs text-accent-soft"
            >
              {block.value}
            </pre>
          );
        }
        if (!block.value.trim()) return null;
        return (
          <p key={idx} className="whitespace-pre-wrap text-sm leading-relaxed text-fg">
            {block.value}
          </p>
        );
      })}
    </div>
  );
}

export function PracticeView({
  bridge,
  data,
}: {
  bridge: LocalBridgeClient;
  data: LocalPracticeListResponse;
}) {
  const [filter, setFilter] = useState<PracticeFilter>("pending");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [initialMode, setInitialMode] = useState<DetailMode>("solve");

  const visible = useMemo(() => {
    return data.items.filter((item) => {
      if (filter === "pending") return item.status !== "completed";
      if (filter === "completed") return item.status === "completed";
      return true;
    });
  }, [data.items, filter]);

  if (selectedRunId) {
    return (
      <PracticeDetail
        bridge={bridge}
        runId={selectedRunId}
        initialMode={initialMode}
        onBack={() => setSelectedRunId(null)}
      />
    );
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-1.5" role="tablist" aria-label="Filtrar prácticas">
          {(
            [
              ["pending", `Pendientes (${data.pending_count})`],
              ["completed", `Completadas (${data.completed_count})`],
              ["all", `Todas (${data.items.length})`],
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

        <p className="text-xs text-slate-400">
          Recordatorio nocturno en Telegram: {String(data.nightly_reminder_hour).padStart(2, "0")}
          :00 · 100% local
        </p>
      </div>

      <section className="overflow-x-auto border border-line-strong/70">
        {visible.length === 0 ? (
          <div className="space-y-2 p-6 text-sm text-slate-400">
            <p>
              {filter === "pending"
                ? "No tienes prácticas pendientes por contestar."
                : "No hay cuestionarios en este filtro todavía."}
            </p>
            <p className="text-xs text-slate-500">
              Cada cuestionario guardado en tu PC aparece aquí automáticamente con sus respuestas
              ocultas para que lo contestes en la noche.
            </p>
          </div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-line text-xs text-slate-400">
              <tr>
                <th className="px-4 py-3 font-medium">Cuestionario</th>
                <th className="px-4 py-3 font-medium">Preguntas</th>
                <th className="px-4 py-3 font-medium">Estado</th>
                <th className="px-4 py-3 font-medium">Tu mejor nota</th>
                <th className="px-4 py-3 font-medium">Fecha</th>
                <th className="px-4 py-3 text-right font-medium">Acción</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line/80">
              {visible.map((item) => {
                const statusPill =
                  item.status === "completed"
                    ? "border-live/30 bg-live/10 text-live-soft"
                    : item.status === "in_progress"
                      ? "border-amber-400/40 bg-amber-500/10 text-amber-200"
                      : "border-accent/40 bg-accent/[0.09] text-accent-soft";
                const statusLabel =
                  item.status === "completed"
                    ? `COMPLETADA (${item.attempts_count})`
                    : item.status === "in_progress"
                      ? `EN PROGRESO (${item.draft_answered_count}/${item.question_count})`
                      : "PENDIENTE";
                const scoreLabel =
                  item.best_correct !== null && item.best_gradable
                    ? `${item.best_correct}/${item.best_gradable} (${Math.round(
                        (item.best_accuracy ?? 0) * 100,
                      )}%)`
                    : item.attempts_count > 0
                      ? "Revisión manual"
                      : "—";

                return (
                  <tr key={item.run_id} className="hover:bg-raised/50">
                    <td className="px-4 py-3">
                      <p className="font-medium text-fg">
                        Quiz {item.quiz_id}
                        {item.has_images && (
                          <ImageIcon
                            className="ml-1.5 inline h-3.5 w-3.5 text-slate-400"
                            aria-label="Incluye imágenes"
                          />
                        )}
                      </p>
                      <p className="text-xs text-slate-400">{item.target_slug}</p>
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">{item.question_count}</td>
                    <td className="px-4 py-3">
                      <span className={`rounded-md border px-2 py-0.5 text-xs ${statusPill}`}>
                        {statusLabel}
                      </span>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-200">{scoreLabel}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-400">
                      {formatDateTime(item.created_at)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex gap-2">
                        {item.attempts_count > 0 && (
                          <button
                            type="button"
                            onClick={() => {
                              setInitialMode("review");
                              setSelectedRunId(item.run_id);
                            }}
                            className="rounded border border-line-strong px-2.5 py-1 text-xs text-slate-200 hover:bg-raised"
                          >
                            Ver repaso
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setInitialMode("solve");
                            setSelectedRunId(item.run_id);
                          }}
                          className="rounded bg-accent px-3 py-1 text-xs font-semibold text-ink hover:bg-accent-strong"
                        >
                          {item.status === "in_progress"
                            ? "Continuar"
                            : item.status === "completed"
                              ? "Repetir"
                              : "Practicar"}
                        </button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}

function PracticeDetail({
  bridge,
  runId,
  initialMode,
  onBack,
}: {
  bridge: LocalBridgeClient;
  runId: string;
  initialMode: DetailMode;
  onBack: () => void;
}) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<DetailMode>(initialMode);
  const [answers, setAnswers] = useState<Record<string, LocalPracticeAnswer>>({});
  const [initializedFor, setInitializedFor] = useState<string | null>(null);
  const [confirmPartial, setConfirmPartial] = useState(false);
  const [selectedAttemptIdx, setSelectedAttemptIdx] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);

  const worksheetQuery = useQuery({
    queryKey: ["local", "practice-detail", runId, bridge.baseUrl],
    queryFn: () => bridge.practiceGet(runId),
  });

  const worksheet = worksheetQuery.data;

  useEffect(() => {
    if (worksheet && initializedFor !== worksheet.run_id) {
      setAnswers(worksheet.draft_answers ?? {});
      setInitializedFor(worksheet.run_id);
    }
  }, [worksheet, initializedFor]);

  const draftMutation = useMutation({
    mutationFn: () => bridge.practiceSaveDraft(runId, answers),
    onSuccess: (res) => {
      setNotice(`Progreso guardado (${res.draft_answered_count} respondidas).`);
      void queryClient.invalidateQueries({ queryKey: ["local", "practice-list"] });
    },
  });

  const submitMutation = useMutation({
    mutationFn: () => bridge.practiceSubmit(runId, answers),
    onSuccess: (res) => {
      setConfirmPartial(false);
      setAnswers({});
      setSelectedAttemptIdx(0);
      setMode("review");
      setNotice(
        res.attempt.obsidian_note_path
          ? "Práctica calificada y guardada también en Obsidian."
          : "Práctica calificada y registrada.",
      );
      queryClient.setQueryData(["local", "practice-detail", runId, bridge.baseUrl], res.worksheet);
      void queryClient.invalidateQueries({ queryKey: ["local", "practice-list"] });
      void queryClient.invalidateQueries({ queryKey: ["local", "health"] });
    },
  });

  const resetMutation = useMutation({
    mutationFn: () => bridge.practiceReset(runId),
    onSuccess: () => {
      setAnswers({});
      setConfirmPartial(false);
      setMode("solve");
      setNotice("Borrador limpio: puedes practicar desde cero.");
      void queryClient.invalidateQueries({ queryKey: ["local", "practice-list"] });
    },
  });

  if (worksheetQuery.isLoading || !worksheet) {
    return (
      <div className="space-y-3">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 text-xs text-slate-300 hover:text-fg"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> Volver a prácticas
        </button>
        <p className="text-sm text-muted">Cargando plantilla de práctica...</p>
      </div>
    );
  }

  const answeredCount = worksheet.questions.filter((q) => isAnswered(answers[q.question_id])).length;
  const missingCount = worksheet.questions.length - answeredCount;
  const activeAttempt: LocalPracticeAttempt | undefined = worksheet.attempts[selectedAttemptIdx];

  function updateAnswer(qid: string, updater: (prev: LocalPracticeAnswer) => LocalPracticeAnswer) {
    setConfirmPartial(false);
    setNotice(null);
    setAnswers((prev) => ({
      ...prev,
      [qid]: updater(prev[qid] ?? emptyAnswer()),
    }));
  }

  function handleSubmitClick() {
    if (missingCount > 0 && !confirmPartial) {
      setConfirmPartial(true);
      return;
    }
    submitMutation.mutate();
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line pb-4">
        <div className="space-y-1">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-fg"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Volver a prácticas
          </button>
          <h2 className="text-base font-semibold text-fg">
            Quiz {worksheet.quiz_id}{" "}
            <span className="font-normal text-slate-400">({worksheet.target_slug})</span>
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {worksheet.attempts.length > 0 && (
            <button
              type="button"
              onClick={() => setMode(mode === "solve" ? "review" : "solve")}
              className="rounded border border-line-strong px-3 py-1.5 text-xs text-slate-200 hover:bg-raised"
            >
              {mode === "solve"
                ? `Ver repaso (${worksheet.attempts.length})`
                : "Volver a contestar"}
            </button>
          )}
          {mode === "solve" && (
            <button
              type="button"
              onClick={() => draftMutation.mutate()}
              disabled={draftMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded border border-line-strong px-3 py-1.5 text-xs text-slate-200 hover:bg-raised disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5" />
              Guardar progreso
            </button>
          )}
          {mode === "review" && (
            <button
              type="button"
              onClick={() => resetMutation.mutate()}
              disabled={resetMutation.isPending}
              className="inline-flex items-center gap-1.5 rounded bg-accent px-3 py-1.5 text-xs font-semibold text-ink hover:bg-accent-strong"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Repetir práctica
            </button>
          )}
        </div>
      </div>

      {notice && (
        <div className="rounded border border-live/30 bg-live/10 px-3 py-2 text-xs text-live-soft">
          {notice}
        </div>
      )}

      {mode === "review" && activeAttempt ? (
        <ReviewSection
          worksheet={worksheet}
          attempt={activeAttempt}
          selectedAttemptIdx={selectedAttemptIdx}
          onSelectAttempt={setSelectedAttemptIdx}
        />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-line bg-panel px-4 py-2.5 text-xs text-slate-300">
            <span>
              <BookOpen className="mr-1.5 inline h-3.5 w-3.5 text-accent" />
              Respuestas ocultas mientras contestas — puedes guardar y volver cuando quieras.
            </span>
            <span className="font-semibold text-fg">
              {answeredCount} / {worksheet.questions.length} respondidas
            </span>
          </div>

          {worksheet.questions.map((q) => (
            <QuestionCard
              key={q.question_id}
              question={q}
              answer={answers[q.question_id] ?? emptyAnswer()}
              onChange={(updater) => updateAnswer(q.question_id, updater)}
            />
          ))}

          {confirmPartial && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded border border-amber-400/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
              <span>
                <AlertTriangle className="mr-1.5 inline h-4 w-4" />
                Faltan <strong>{missingCount}</strong> pregunta(s) sin responder. ¿Enviar y
                calificar de todos modos?
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setConfirmPartial(false)}
                  className="rounded border border-amber-300/40 px-3 py-1 text-xs hover:bg-amber-500/20"
                >
                  Seguir respondiendo
                </button>
                <button
                  type="button"
                  onClick={() => submitMutation.mutate()}
                  disabled={submitMutation.isPending}
                  className="rounded bg-amber-300 px-3 py-1 text-xs font-semibold text-ink hover:bg-amber-200"
                >
                  Enviar de todos modos
                </button>
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line pt-4">
            <span className="text-xs text-slate-400">
              Al calificar verás tu nota, tus errores y las respuestas de referencia.
            </span>
            <button
              type="button"
              onClick={handleSubmitClick}
              disabled={submitMutation.isPending}
              className="inline-flex items-center gap-2 rounded bg-accent px-4 py-2 text-xs font-semibold text-ink hover:bg-accent-strong disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              {submitMutation.isPending ? "Calificando..." : "Terminar y calificar"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function QuestionCard({
  question,
  answer,
  onChange,
}: {
  question: LocalPracticeQuestion;
  answer: LocalPracticeAnswer;
  onChange: (updater: (prev: LocalPracticeAnswer) => LocalPracticeAnswer) => void;
}) {
  const isChoice =
    question.question_type === "single_choice" ||
    question.question_type === "multiple_choice" ||
    question.question_type === "true_false";

  return (
    <section className="space-y-3 rounded border border-line-strong/80 bg-panel p-4">
      <div className="flex items-center justify-between gap-2 text-xs text-slate-400">
        <span className="font-semibold text-fg">Pregunta {question.question_index + 1}</span>
        <span>{question.question_type}</span>
      </div>

      <BlocksView blocks={question.content} />

      {isChoice && (
        <div className="space-y-2 pt-1">
          {question.options.map((opt) => {
            const checked = answer.selected.includes(opt.id);
            const multi = question.question_type === "multiple_choice";
            return (
              <label
                key={opt.id}
                className={`flex cursor-pointer items-start gap-2.5 rounded border px-3 py-2 text-sm transition-colors ${
                  checked
                    ? "border-accent/60 bg-accent/[0.09] text-fg"
                    : "border-line bg-ink/50 text-slate-200 hover:bg-raised/60"
                }`}
              >
                <input
                  type={multi ? "checkbox" : "radio"}
                  name={`practice_${question.question_id}`}
                  checked={checked}
                  onChange={() => {
                    onChange((prev) => {
                      if (!multi) {
                        return { ...prev, selected: [opt.id] };
                      }
                      const next = prev.selected.includes(opt.id)
                        ? prev.selected.filter((id) => id !== opt.id)
                        : [...prev.selected, opt.id];
                      return { ...prev, selected: next };
                    });
                  }}
                  className="mt-1 accent-accent"
                />
                <div className="min-w-0 flex-1">
                  <BlocksView blocks={opt.content} />
                </div>
              </label>
            );
          })}
        </div>
      )}

      {question.question_type === "select" && (
        <select
          aria-label={`Respuesta pregunta ${question.question_index + 1}`}
          value={answer.selected[0] !== undefined ? String(answer.selected[0]) : ""}
          onChange={(e) => {
            const val = e.target.value;
            onChange((prev) => ({ ...prev, selected: val ? [Number(val)] : [] }));
          }}
          className="w-full rounded border border-line-strong bg-ink px-3 py-2 text-sm text-fg"
        >
          <option value="">Selecciona una opción...</option>
          {question.options.map((opt, idx) => {
            const label =
              opt.content
                .map((b) => b.value)
                .filter(Boolean)
                .join(" ") || `Opción ${idx + 1}`;
            return (
              <option key={opt.id} value={String(opt.id)}>
                {label}
              </option>
            );
          })}
        </select>
      )}

      {question.question_type === "matching" && question.matching_prompts.length > 0 && (
        <div className="space-y-2 pt-1">
          {question.matching_prompts.map((prompt) => (
            <div key={prompt} className="grid gap-2 sm:grid-cols-2">
              <span className="self-center text-xs text-slate-300">{prompt}</span>
              {question.matching_choices.length > 0 ? (
                <select
                  aria-label={prompt}
                  value={answer.answer_fields[prompt] ?? ""}
                  onChange={(e) =>
                    onChange((prev) => ({
                      ...prev,
                      answer_fields: { ...prev.answer_fields, [prompt]: e.target.value },
                    }))
                  }
                  className="rounded border border-line-strong bg-ink px-2.5 py-1.5 text-xs text-fg"
                >
                  <option value="">Elegir...</option>
                  {question.matching_choices.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  type="text"
                  aria-label={prompt}
                  value={answer.answer_fields[prompt] ?? ""}
                  onChange={(e) =>
                    onChange((prev) => ({
                      ...prev,
                      answer_fields: { ...prev.answer_fields, [prompt]: e.target.value },
                    }))
                  }
                  className="rounded border border-line-strong bg-ink px-2.5 py-1.5 text-xs text-fg"
                />
              )}
            </div>
          ))}
        </div>
      )}

      {!isChoice &&
        question.question_type !== "select" &&
        !(question.question_type === "matching" && question.matching_prompts.length > 0) && (
          <textarea
            rows={question.question_type === "numeric" ? 1 : 4}
            inputMode={question.question_type === "numeric" ? "decimal" : "text"}
            placeholder={
              question.question_type === "numeric"
                ? "Escribe el valor numérico..."
                : "Escribe tu respuesta aquí..."
            }
            value={answer.answer_text ?? ""}
            onChange={(e) =>
              onChange((prev) => ({
                ...prev,
                answer_text: e.target.value,
              }))
            }
            className="w-full rounded border border-line-strong bg-ink px-3 py-2 text-sm text-fg placeholder:text-slate-500"
          />
        )}
    </section>
  );
}

function ReviewSection({
  worksheet,
  attempt,
  selectedAttemptIdx,
  onSelectAttempt,
}: {
  worksheet: LocalPracticeWorksheet;
  attempt: LocalPracticeAttempt;
  selectedAttemptIdx: number;
  onSelectAttempt: (idx: number) => void;
}) {
  const qById = useMemo(
    () => Object.fromEntries(worksheet.questions.map((q) => [q.question_id, q])),
    [worksheet.questions],
  );
  const pct = attempt.accuracy !== null ? `${Math.round(attempt.accuracy * 100)}%` : "—";

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <StatBox label="Aciertos" value={`${attempt.correct_count}/${attempt.gradable_count}`} />
        <StatBox label="Precisión" value={pct} />
        <StatBox label="Revisión manual" value={String(attempt.self_review_count)} />
        <StatBox label="Sin responder" value={String(attempt.unanswered_count)} />
      </div>

      {worksheet.attempts.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-slate-400">Intentos anteriores:</span>
          {worksheet.attempts.map((a, idx) => (
            <button
              key={a.attempt_id}
              type="button"
              onClick={() => onSelectAttempt(idx)}
              className={`rounded border px-2 py-1 ${
                idx === selectedAttemptIdx
                  ? "border-accent bg-accent/[0.09] text-fg"
                  : "border-line text-slate-400 hover:text-fg"
              }`}
            >
              #{worksheet.attempts.length - idx} ({a.correct_count}/{a.gradable_count}) ·{" "}
              {a.source}
            </button>
          ))}
        </div>
      )}

      <div className="space-y-3">
        {attempt.items.map((item) => (
          <FeedbackCard key={item.question_id} item={item} question={qById[item.question_id]} />
        ))}
      </div>
    </div>
  );
}

function StatBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded border border-line-strong/80 bg-panel px-4 py-3">
      <p className="text-xs text-slate-400">{label}</p>
      <p className="mt-1 text-lg font-semibold text-fg">{value}</p>
    </div>
  );
}

function FeedbackCard({
  item,
  question,
}: {
  item: LocalPracticeFeedback;
  question: LocalPracticeQuestion | undefined;
}) {
  const borderClass =
    item.verdict === "correct"
      ? "border-live/50"
      : item.verdict === "incorrect"
        ? "border-rose-500/50"
        : item.verdict === "self_review"
          ? "border-amber-400/50"
          : "border-line-strong";

  const sourceLabel =
    item.reference_source === "official_correct"
      ? "Clave confirmada"
      : item.reference_source === "official_wrong_ai"
        ? "⚠️ La IA falló esta pregunta en Moodle — revisar apuntes"
        : item.reference_source === "ai_pending"
          ? "Referencia IA (pendiente de nota oficial)"
          : "Sin referencia";

  return (
    <section className={`space-y-2.5 rounded border ${borderClass} bg-panel p-4`}>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 font-semibold text-fg">
          {item.verdict === "correct" && <CheckCircle2 className="h-4 w-4 text-live" />}
          {item.verdict === "incorrect" && <XCircle className="h-4 w-4 text-rose-400" />}
          {item.verdict === "self_review" && <AlertTriangle className="h-4 w-4 text-amber-300" />}
          Pregunta {item.question_index + 1} · {item.verdict}
        </span>
        <span className="text-slate-400">{sourceLabel}</span>
      </div>

      {question && <BlocksView blocks={question.content} />}

      <div className="grid gap-2 rounded border border-line bg-ink/70 p-3 text-xs sm:grid-cols-2">
        <div>
          <p className="text-slate-400">Tu respuesta</p>
          <p className="mt-0.5 text-fg">{item.user_display}</p>
        </div>
        <div>
          <p className="text-slate-400">Referencia</p>
          <p className="mt-0.5 text-slate-200">{item.reference_display}</p>
        </div>
      </div>

      {item.grading_note && (
        <p className="text-xs text-slate-400">Nota de evaluación: {item.grading_note}</p>
      )}
    </section>
  );
}
