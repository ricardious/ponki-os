import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type { PonkiApiClient } from "../api/client";
import type {
  AIProviderName,
  BenchmarkCreateRequest,
  BenchmarkEngine,
  BenchmarkMode,
  BenchmarkQuestionResultView,
  BenchmarkResolveUrlResponse,
  BenchmarkResultsResponse,
  BenchmarkRunView,
  ContextMode,
  MoodleAuthMode,
  MultimodalMode,
  ResponseMode,
  TimeoutPolicy,
  WorkerView,
} from "../api/types";
import { Pane } from "../components/Pane";

interface BenchmarksViewProps {
  client: PonkiApiClient;
  workers: WorkerView[];
}

function fmtPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return "pendiente";
  return `${(value * 100).toFixed(1)}%`;
}

function fmtMs(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value)} ms`;
}

function statusTone(status: string): string {
  if (status === "completed" || status === "graded" || status === "connected") {
    return "text-live border-live/40 bg-live/10";
  }
  if (
    status === "running" ||
    status === "partially_graded" ||
    status === "partially_completed" ||
    status === "session_expired" ||
    status === "authentication_required" ||
    status === "awaiting_manual_auth"
  ) {
    return "text-amber-300 border-amber-400/40 bg-amber-400/10";
  }
  if (
    status === "failed" ||
    status === "cancelled" ||
    status === "access_denied" ||
    status === "quiz_unavailable"
  ) {
    return "text-rose-300 border-rose-500/40 bg-rose-500/10";
  }
  return "text-muted border-line-strong bg-sunken";
}

function triggerDownload(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

function resultsToCsv(data: BenchmarkResultsResponse): string {
  const header = [
    "question_index",
    "question_id",
    "question_key",
    "question_type",
    "is_visual",
    "provider",
    "model",
    "status",
    "selected",
    "selected_option_keys",
    "answer_text",
    "correct",
    "score",
    "max_score",
    "grading_source",
    "extraction_ms",
    "inference_ms",
    "submission_ms",
    "total_ms",
    "mcp_calls",
  ];
  const esc = (v: unknown) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
  };
  const rows = data.results.map((r) =>
    [
      r.question_index,
      r.question_id,
      r.question_key,
      r.question_type,
      r.is_visual,
      r.provider,
      r.model,
      r.status,
      JSON.stringify(r.selected),
      JSON.stringify(r.selected_option_keys),
      r.answer_text ?? "",
      r.correct === null ? "" : String(r.correct),
      r.score ?? "",
      r.max_score ?? "",
      r.grading_source ?? "",
      r.extraction_ms,
      r.inference_ms,
      r.submission_ms,
      r.total_ms,
      r.mcp_calls,
    ]
      .map(esc)
      .join(","),
  );
  return [header.join(","), ...rows].join("\n");
}

export function BenchmarksView({ client, workers }: BenchmarksViewProps) {
  const queryClient = useQueryClient();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  // Target / connection registration state
  const [tSlug, setTSlug] = useState("moodle-lab");
  const [tLabel, setTLabel] = useState("Moodle Lab Local");
  const [tAccountLabel, setTAccountLabel] = useState("");
  const [tUrl, setTUrl] = useState("https://moodle-lab.example.edu");
  const [tAuthMode, setTAuthMode] = useState<MoodleAuthMode>("persistent_session");
  const [tIsDefault, setTIsDefault] = useState(false);

  // Benchmark run creation state
  const [moodleUrl, setMoodleUrl] = useState("");
  const [resolvedUrl, setResolvedUrl] = useState<BenchmarkResolveUrlResponse | null>(null);
  const [defaultsHydrated, setDefaultsHydrated] = useState(false);
  const [target, setTarget] = useState("");
  const [quizId, setQuizId] = useState("42");
  const [mode, setMode] = useState<BenchmarkMode>("direct");
  const [engine, setEngine] = useState<BenchmarkEngine>("persistent_browser");
  const [provider, setProvider] = useState<AIProviderName>("openai");
  const [model, setModel] = useState("gpt-4o-mini");
  const [questionTimeoutMs, setQuestionTimeoutMs] = useState(15000);
  const [examTimeoutMs, setExamTimeoutMs] = useState(600000);
  const [responseMode, setResponseMode] = useState<ResponseMode>("immediate");
  const [contextMode, setContextMode] = useState<ContextMode>("independent");
  const [concurrency, setConcurrency] = useState(1);
  const [timeoutPolicy, setTimeoutPolicy] = useState<TimeoutPolicy>("skip");
  const [mmEnabled, setMmEnabled] = useState(true);
  const [mmMode, setMmMode] = useState<MultimodalMode>("native");
  const [mmOcr, setMmOcr] = useState(false);

  // Answer keys import state
  const [keysJson, setKeysJson] = useState("");

  const targetsQuery = useQuery({
    queryKey: ["benchmarks", "targets", client.baseUrl],
    queryFn: () => client.listBenchmarkTargets(),
  });

  const defaultsQuery = useQuery({
    queryKey: ["benchmarks", "defaults", client.baseUrl],
    queryFn: () => client.getBenchmarkDefaults(),
  });

  useEffect(() => {
    const d = defaultsQuery.data;
    if (!d || defaultsHydrated) return;
    if (d.default_target) setTarget(d.default_target);
    setMode(d.mode);
    setEngine(d.engine);
    setProvider(d.provider);
    setModel(d.model);
    setQuestionTimeoutMs(d.execution.question_timeout_ms);
    setExamTimeoutMs(d.execution.exam_timeout_ms);
    setResponseMode(d.execution.response_mode);
    setContextMode(d.execution.context_mode);
    setConcurrency(d.execution.concurrency);
    setTimeoutPolicy(d.execution.timeout_policy);
    setMmEnabled(d.multimodal.enabled);
    setMmMode(d.multimodal.mode);
    setMmOcr(d.multimodal.ocr_enabled);
    setDefaultsHydrated(true);
  }, [defaultsQuery.data, defaultsHydrated]);

  const runsQuery = useQuery({
    queryKey: ["benchmarks", "runs", client.baseUrl],
    queryFn: () => client.listBenchmarks(),
    refetchInterval: 10_000,
  });

  const compareQuery = useQuery({
    queryKey: ["benchmarks", "compare", client.baseUrl],
    queryFn: () => client.compareBenchmarks(),
  });

  const targets = targetsQuery.data?.items ?? [];
  const runs = runsQuery.data?.items ?? [];
  const activeRunId = selectedRunId ?? runs[0]?.id ?? null;

  const resultsQuery = useQuery({
    queryKey: ["benchmarks", "results", client.baseUrl, activeRunId],
    queryFn: () => client.getBenchmarkResults(activeRunId!),
    enabled: Boolean(activeRunId),
  });

  const effectiveTarget = target || targets[0]?.slug || "";
  const benchWorkers = workers.filter((w) => w.capabilities.includes("benchmark_moodle"));
  const onlineBenchWorkers = benchWorkers.filter((w) => w.online);

  const registerTargetMut = useMutation({
    mutationFn: () =>
      client.registerBenchmarkTarget({
        slug: tSlug.trim(),
        label: tLabel.trim(),
        account_label: tAccountLabel.trim() || null,
        base_url: tUrl.trim(),
        auth_mode: tAuthMode,
        is_default: tIsDefault,
      }),
    onSuccess: (created) => {
      setErrMsg(null);
      setNotice(`Conexión Moodle "${created.slug}" registrada.`);
      setTarget(created.slug);
      void queryClient.invalidateQueries({ queryKey: ["benchmarks", "targets"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const createRunMut = useMutation({
    mutationFn: (body: BenchmarkCreateRequest) => client.createBenchmark(body),
    onSuccess: (run) => {
      setErrMsg(null);
      setNotice(`Benchmark ${run.id.slice(0, 8)} encolado para ejecución local.`);
      setSelectedRunId(run.id);
      void queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const resolveUrlMut = useMutation({
    mutationFn: (url: string) => client.resolveBenchmarkUrl(url),
    onSuccess: (res) => {
      setErrMsg(null);
      setResolvedUrl(res);
      if (res.registered && res.target) {
        setTarget(res.target.slug);
        if (res.parsed.quiz_id) setQuizId(res.parsed.quiz_id);
        setNotice(res.message);
      } else if (res.requires_account_selection) {
        if (res.parsed.quiz_id) setQuizId(res.parsed.quiz_id);
        setNotice(res.message);
      } else {
        setErrMsg(res.message);
        const portPart = res.parsed.port ? `:${res.parsed.port}` : "";
        setTUrl(`${res.parsed.scheme}://${res.parsed.host}${portPart}${res.parsed.base_path}`);
      }
    },
    onError: (e: Error) => {
      setResolvedUrl(null);
      setErrMsg(e.message);
    },
  });

  const saveDefaultsMut = useMutation({
    mutationFn: () =>
      client.updateBenchmarkDefaults({
        default_target: effectiveTarget || null,
        mode,
        engine,
        provider,
        model: model.trim(),
        execution: {
          question_timeout_ms: Number(questionTimeoutMs),
          exam_timeout_ms: Number(examTimeoutMs),
          response_mode: responseMode,
          context_mode: contextMode,
          concurrency: Number(concurrency),
          timeout_policy: timeoutPolicy,
        },
        multimodal: {
          enabled: mmEnabled,
          mode: mmEnabled ? mmMode : "disabled",
          preserve_original: true,
          cache_enabled: true,
          ocr_enabled: mmOcr,
          screenshot_fallback: true,
        },
      }),
    onSuccess: () => {
      setErrMsg(null);
      setNotice("Configuración predeterminada guardada.");
      void queryClient.invalidateQueries({ queryKey: ["benchmarks", "defaults"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const cancelRunMut = useMutation({
    mutationFn: (id: string) => client.cancelBenchmark(id, "Cancelado desde dashboard"),
    onSuccess: (run) => {
      setErrMsg(null);
      setNotice(`Benchmark ${run.id.slice(0, 8)} cancelado.`);
      void queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const syncGradesMut = useMutation({
    mutationFn: (id: string) => client.syncBenchmarkGrades(id),
    onSuccess: (resp) => {
      setErrMsg(null);
      setNotice(
        `Sincronización diferida de notas encolada (trabajo ${resp.job_id.slice(0, 8)}). Sin gastar tokens de IA.`,
      );
      void queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const manualGradeMut = useMutation({
    mutationFn: ({
      runId,
      questionId,
      correct,
      score,
      maxScore,
      note,
    }: {
      runId: string;
      questionId: string;
      correct: boolean | null;
      score: number | null;
      maxScore: number | null;
      note?: string;
    }) =>
      client.manualGradeBenchmark(runId, {
        grades: [
          {
            question_id: questionId,
            correct,
            score,
            max_score: maxScore,
            note: note ?? null,
          },
        ],
        source: "manual",
      }),
    onSuccess: () => {
      setErrMsg(null);
      setNotice("Calificación manual guardada y métricas recalculadas.");
      void queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
    },
    onError: (e: Error) => setErrMsg(e.message),
  });

  const importKeysMut = useMutation({
    mutationFn: ({ runId, raw }: { runId: string; raw: string }) => {
      const parsed = JSON.parse(raw) as unknown;
      const entries = Array.isArray(parsed)
        ? parsed
        : ((parsed as { entries?: unknown[] }).entries ?? []);
      return client.importBenchmarkAnswerKeys(runId, {
        entries: entries as Array<Record<string, unknown>>,
        source: "key_import",
      });
    },
    onSuccess: (res) => {
      setErrMsg(null);
      setKeysJson("");
      setNotice(
        `Respuestas correctas importadas. Estado: ${res.run.evaluation_status} · Precisión: ${fmtPct(res.run.metrics.accuracy)}`,
      );
      void queryClient.invalidateQueries({ queryKey: ["benchmarks"] });
    },
    onError: (e: Error) => setErrMsg(`Error importando claves JSON: ${e.message}`),
  });

  function handleLaunch(e: React.FormEvent) {
    e.preventDefault();
    const cleanedUrl = moodleUrl.trim();
    if (!cleanedUrl && !effectiveTarget) {
      setErrMsg("Pega un enlace Moodle autorizado o registra/selecciona un target primero.");
      return;
    }
    const payload: BenchmarkCreateRequest = {
      ...(cleanedUrl
        ? {
            moodle_url: cleanedUrl,
            ...(target ? { target } : {}),
          }
        : { target: effectiveTarget, quiz_id: quizId.trim() }),
      mode,
      engine,
      provider,
      model: model.trim(),
      execution: {
        question_timeout_ms: Number(questionTimeoutMs),
        exam_timeout_ms: Number(examTimeoutMs),
        response_mode: responseMode,
        context_mode: contextMode,
        concurrency: Number(concurrency),
        timeout_policy: timeoutPolicy,
      },
      multimodal: {
        enabled: mmEnabled,
        mode: mmEnabled ? mmMode : "disabled",
        preserve_original: true,
        cache_enabled: true,
        ocr_enabled: mmOcr,
        screenshot_fallback: true,
      },
    };
    createRunMut.mutate(payload);
  }

  const detail = resultsQuery.data ?? null;

  return (
    <div className="space-y-6">
      {/* Worker status & notices */}
      <div className="flex flex-wrap items-center justify-between gap-3 border border-line bg-sunken px-3 py-2 text-[12px]">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-muted">Workers benchmark:</span>
          <span className={onlineBenchWorkers.length > 0 ? "text-live" : "text-amber-300"}>
            {onlineBenchWorkers.length} en línea / {benchWorkers.length} registrados
          </span>
          <span className="text-faint">|</span>
          <span className="text-muted">Targets autorizados:</span>
          <span className="text-fg">{targets.length}</span>
        </div>
        <span className="text-[11px] text-faint">
          Solo instancias Moodle de laboratorio autorizadas · ejecución y calificación independientes
        </span>
      </div>

      {notice && (
        <div className="border border-live/40 bg-live/10 px-3 py-2 text-[12px] text-live">
          {notice}
        </div>
      )}
      {errMsg && (
        <div className="border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-[12px] text-rose-300">
          {errMsg}
        </div>
      )}

      {/* Top grid: Authorized targets + Create benchmark */}
      <div className="grid gap-6 lg:grid-cols-12">
        <Pane
          title="targets autorizados"
          meta={`${targets.length}`}
          className="lg:col-span-5"
          bodyClassName="space-y-4 p-3"
        >
          {targets.length === 0 ? (
            <p className="text-[12px] text-muted">
              Aún no hay instancias Moodle de laboratorio registradas.
            </p>
          ) : (
            <ul className="space-y-1.5 text-[12px]">
              {targets.map((t) => (
                <li
                  key={t.id}
                  className="space-y-1 border border-line bg-sunken px-2.5 py-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <span className="font-semibold text-fg">{t.slug}</span>
                      {t.is_default && (
                        <span className="ml-1.5 border border-accent/40 bg-accent/10 px-1 py-0.5 text-[10px] text-accent">
                          default
                        </span>
                      )}
                      <span className="ml-2 text-muted">{t.account_label || t.label}</span>
                      <div className="truncate text-[11px] text-faint">{t.base_url}</div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <span
                        className={`border px-1.5 py-0.5 text-[10.5px] ${statusTone(t.connection_status)}`}
                      >
                        {t.connection_status}
                      </span>
                      <span className="border border-line-strong px-1.5 py-0.5 text-[10.5px] text-muted">
                        {t.auth_mode}
                      </span>
                    </div>
                  </div>
                  {t.status_detail && (
                    <div className="text-[11px] text-amber-300">{t.status_detail}</div>
                  )}
                </li>
              ))}
            </ul>
          )}

          <form
            onSubmit={(e) => {
              e.preventDefault();
              registerTargetMut.mutate();
            }}
            className="space-y-2 border-t border-line pt-3 text-[12px]"
          >
            <div className="text-[11px] uppercase tracking-wider text-muted">
              Registrar target de laboratorio (sin contraseñas)
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Slug</span>
                <input
                  value={tSlug}
                  onChange={(e) => setTSlug(e.target.value)}
                  aria-label="Target slug"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                  required
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Nombre</span>
                <input
                  value={tLabel}
                  onChange={(e) => setTLabel(e.target.value)}
                  aria-label="Target label"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                  required
                />
              </label>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <label className="col-span-2 space-y-1">
                <span className="text-[11px] text-muted">URL Moodle autorizada</span>
                <input
                  value={tUrl}
                  onChange={(e) => setTUrl(e.target.value)}
                  aria-label="Target URL"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                  required
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Modalidad auth</span>
                <select
                  value={tAuthMode}
                  onChange={(e) => setTAuthMode(e.target.value as MoodleAuthMode)}
                  aria-label="Modalidad auth"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="persistent_session">persistent_session</option>
                  <option value="credentials">credentials</option>
                  <option value="api_token">api_token</option>
                </select>
              </label>
            </div>
            <div className="grid grid-cols-2 items-end gap-2">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Cuenta (etiqueta opcional)</span>
                <input
                  value={tAccountLabel}
                  onChange={(e) => setTAccountLabel(e.target.value)}
                  placeholder="ej. estudiante-lab-1"
                  aria-label="Cuenta etiqueta"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                />
              </label>
              <label className="flex items-center gap-1.5 pb-1 text-[11px] text-fg">
                <input
                  type="checkbox"
                  checked={tIsDefault}
                  onChange={(e) => setTIsDefault(e.target.checked)}
                />
                Predeterminada en dominio
              </label>
            </div>
            <button
              type="submit"
              disabled={registerTargetMut.isPending}
              className="border border-accent bg-accent/15 px-3 py-1 text-[12px] font-semibold text-accent hover:bg-accent hover:text-ink disabled:opacity-50"
            >
              {registerTargetMut.isPending ? "Guardando..." : "Registrar target"}
            </button>
          </form>
        </Pane>

        <Pane
          title="nuevo benchmark"
          tone="accent"
          className="lg:col-span-7"
          bodyClassName="p-3"
        >
          <form onSubmit={handleLaunch} className="space-y-3 text-[12px]">
            <div className="space-y-1.5 border border-line bg-sunken/70 p-2.5">
              <label className="block space-y-1">
                <span className="text-[11px] text-muted">
                  Enlace Moodle directo (opcional — detecta target, quiz e intento automáticamente)
                </span>
                <div className="flex gap-2">
                  <input
                    value={moodleUrl}
                    onChange={(e) => {
                      setMoodleUrl(e.target.value);
                      if (resolvedUrl) setResolvedUrl(null);
                    }}
                    placeholder="https://moodle-lab.example.edu/mod/quiz/view.php?id=42"
                    aria-label="Enlace Moodle"
                    className="min-w-0 flex-1 border border-line-strong bg-sunken px-2 py-1 text-fg"
                  />
                  <button
                    type="button"
                    disabled={!moodleUrl.trim() || resolveUrlMut.isPending}
                    onClick={() => resolveUrlMut.mutate(moodleUrl.trim())}
                    className="shrink-0 border border-line-strong px-2.5 py-1 text-[11px] text-fg hover:border-accent disabled:opacity-50"
                  >
                    {resolveUrlMut.isPending ? "Validando..." : "Verificar enlace"}
                  </button>
                </div>
              </label>
              {resolvedUrl && (
                <div className="space-y-1.5 text-[11px]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span
                      className={
                        resolvedUrl.registered && !resolvedUrl.requires_account_selection
                          ? "text-live"
                          : "text-amber-300"
                      }
                    >
                      {resolvedUrl.requires_account_selection
                        ? `👥 Varias cuentas en ${resolvedUrl.parsed.host}: elige una abajo`
                        : resolvedUrl.registered
                          ? `✓ ${resolvedUrl.target?.slug} (${resolvedUrl.target?.connection_status}) · ${resolvedUrl.parsed.page_kind} · quiz=${resolvedUrl.parsed.quiz_id ?? "—"} · intento=${resolvedUrl.parsed.attempt_id ?? "nuevo"}`
                          : `⚠ Dominio no registrado (${resolvedUrl.parsed.host})`}
                    </span>
                    {resolvedUrl.recommended_action === "sync_grades" &&
                      resolvedUrl.existing_run_id && (
                        <button
                          type="button"
                          onClick={() => syncGradesMut.mutate(resolvedUrl.existing_run_id!)}
                          className="border border-live/50 px-2 py-0.5 text-[11px] text-live hover:bg-live/15"
                        >
                          Sincronizar notas de esta revisión
                        </button>
                      )}
                  </div>
                  {resolvedUrl.requires_account_selection &&
                    resolvedUrl.matching_targets.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {resolvedUrl.matching_targets.map((cand) => (
                          <button
                            key={cand.slug}
                            type="button"
                            onClick={() => {
                              setTarget(cand.slug);
                              setNotice(`Cuenta seleccionada: ${cand.slug}`);
                            }}
                            className={`border px-2 py-0.5 text-[11px] ${
                              target === cand.slug
                                ? "border-accent bg-accent/15 text-accent"
                                : "border-line-strong text-fg hover:border-accent"
                            }`}
                          >
                            {cand.slug} ({cand.auth_mode} · {cand.connection_status})
                          </button>
                        ))}
                      </div>
                    )}
                </div>
              )}
            </div>

            <div className="grid gap-2 sm:grid-cols-3">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Target Moodle</span>
                <select
                  value={effectiveTarget}
                  onChange={(e) => setTarget(e.target.value)}
                  aria-label="Target Moodle"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  {targets.length === 0 && <option value="">(sin targets)</option>}
                  {targets.map((t) => (
                    <option key={t.slug} value={t.slug}>
                      {t.slug}
                    </option>
                  ))}
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Quiz ID</span>
                <input
                  value={quizId}
                  onChange={(e) => setQuizId(e.target.value)}
                  aria-label="Quiz ID"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                  required={!moodleUrl.trim()}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Modalidad</span>
                <select
                  value={mode}
                  onChange={(e) => setMode(e.target.value as BenchmarkMode)}
                  aria-label="Modalidad"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="direct">direct</option>
                  <option value="mcp">mcp</option>
                  <option value="browser">browser</option>
                </select>
              </label>
            </div>

            <div className="grid gap-2 sm:grid-cols-3">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Proveedor</span>
                <select
                  value={provider}
                  onChange={(e) => setProvider(e.target.value as AIProviderName)}
                  aria-label="Proveedor"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="openai">openai</option>
                  <option value="ollama">ollama</option>
                  <option value="opencode">opencode</option>
                  <option value="codex">codex</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Modelo</span>
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  aria-label="Modelo"
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                  required
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Motor</span>
                <select
                  value={engine}
                  onChange={(e) => setEngine(e.target.value as BenchmarkEngine)}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="persistent_browser">persistent_browser</option>
                  <option value="rest">rest</option>
                </select>
              </label>
            </div>

            <div className="grid gap-2 sm:grid-cols-4">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Timeout preg. (ms)</span>
                <input
                  type="number"
                  min={250}
                  value={questionTimeoutMs}
                  onChange={(e) => setQuestionTimeoutMs(Number(e.target.value))}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Timeout examen (ms)</span>
                <input
                  type="number"
                  min={1000}
                  value={examTimeoutMs}
                  onChange={(e) => setExamTimeoutMs(Number(e.target.value))}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Contexto</span>
                <select
                  value={contextMode}
                  onChange={(e) => setContextMode(e.target.value as ContextMode)}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="independent">independent</option>
                  <option value="cumulative">cumulative</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Política timeout</span>
                <select
                  value={timeoutPolicy}
                  onChange={(e) => setTimeoutPolicy(e.target.value as TimeoutPolicy)}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="skip">skip</option>
                  <option value="fail">fail</option>
                  <option value="abort">abort</option>
                </select>
              </label>
            </div>

            <div className="grid gap-2 sm:grid-cols-4">
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Modo respuesta</span>
                <select
                  value={responseMode}
                  onChange={(e) => setResponseMode(e.target.value as ResponseMode)}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                >
                  <option value="immediate">immediate</option>
                  <option value="fixed_delay">fixed_delay</option>
                  <option value="timeout">timeout</option>
                  <option value="adaptive">adaptive</option>
                  <option value="unlimited_per_question">unlimited_per_question</option>
                </select>
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Concurrencia</span>
                <input
                  type="number"
                  min={1}
                  max={8}
                  value={concurrency}
                  onChange={(e) => setConcurrency(Number(e.target.value))}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg"
                />
              </label>
              <label className="space-y-1">
                <span className="text-[11px] text-muted">Multimodal</span>
                <select
                  value={mmMode}
                  onChange={(e) => setMmMode(e.target.value as MultimodalMode)}
                  disabled={!mmEnabled}
                  className="w-full border border-line-strong bg-sunken px-2 py-1 text-fg disabled:opacity-50"
                >
                  <option value="native">native</option>
                  <option value="ocr">ocr (experimental)</option>
                  <option value="description">description</option>
                  <option value="disabled">disabled</option>
                </select>
              </label>
              <div className="flex flex-col justify-end gap-1 pb-0.5 text-[11px]">
                <label className="flex items-center gap-1.5 text-fg">
                  <input
                    type="checkbox"
                    checked={mmEnabled}
                    onChange={(e) => setMmEnabled(e.target.checked)}
                  />
                  Imágenes activas
                </label>
                <label className="flex items-center gap-1.5 text-muted">
                  <input
                    type="checkbox"
                    checked={mmOcr}
                    onChange={(e) => setMmOcr(e.target.checked)}
                  />
                  OCR opcional (off)
                </label>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-end gap-3 pt-1">
              <button
                type="button"
                disabled={saveDefaultsMut.isPending}
                onClick={() => saveDefaultsMut.mutate()}
                className="border border-line-strong px-3 py-1.5 text-[12px] text-fg hover:border-accent disabled:opacity-50"
              >
                {saveDefaultsMut.isPending ? "Guardando..." : "Guardar predeterminados"}
              </button>
              <button
                type="submit"
                disabled={createRunMut.isPending}
                className="bg-accent px-4 py-1.5 text-[12px] font-semibold text-ink hover:bg-accent-strong disabled:opacity-50"
              >
                {createRunMut.isPending ? "Encolando..." : "Iniciar benchmark"}
              </button>
            </div>
          </form>
        </Pane>
      </div>

      {/* Runs list */}
      <Pane title="ejecuciones de benchmark" meta={`${runs.length} runs`} bodyClassName="p-3">
        {runs.length === 0 ? (
          <p className="text-[12px] text-muted">No hay ejecuciones de benchmark todavía.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[12px]">
              <thead>
                <tr className="border-b border-line text-[11px] uppercase text-muted">
                  <th className="py-1.5 pr-3">Run</th>
                  <th className="py-1.5 pr-3">Target / Quiz</th>
                  <th className="py-1.5 pr-3">Modo</th>
                  <th className="py-1.5 pr-3">Proveedor / Modelo</th>
                  <th className="py-1.5 pr-3">Ejecución</th>
                  <th className="py-1.5 pr-3">Evaluación</th>
                  <th className="py-1.5 pr-3">Precisión</th>
                  <th className="py-1.5 pr-3">p50</th>
                  <th className="py-1.5">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run: BenchmarkRunView) => {
                  const isSel = run.id === activeRunId;
                  const canCancel =
                    run.execution_status === "pending" || run.execution_status === "running";
                  return (
                    <tr
                      key={run.id}
                      onClick={() => setSelectedRunId(run.id)}
                      className={`cursor-pointer border-b border-line/60 ${
                        isSel ? "bg-raised" : "hover:bg-sunken"
                      }`}
                    >
                      <td className="py-2 pr-3 font-semibold text-accent">{run.id.slice(0, 8)}</td>
                      <td className="py-2 pr-3 text-fg">
                        {run.target_slug} / #{run.quiz_id}
                      </td>
                      <td className="py-2 pr-3 text-muted">{run.mode}</td>
                      <td className="py-2 pr-3 text-fg">
                        {run.provider}/{run.model}
                      </td>
                      <td className="py-2 pr-3">
                        <span
                          className={`inline-block border px-1.5 py-0.5 text-[10.5px] ${statusTone(run.execution_status)}`}
                        >
                          {run.execution_status}
                        </span>
                      </td>
                      <td className="py-2 pr-3">
                        <span
                          className={`inline-block border px-1.5 py-0.5 text-[10.5px] ${statusTone(run.evaluation_status)}`}
                        >
                          {run.evaluation_status}
                        </span>
                      </td>
                      <td className="py-2 pr-3 tabular-nums">{fmtPct(run.metrics.accuracy)}</td>
                      <td className="py-2 pr-3 tabular-nums text-muted">
                        {fmtMs(run.metrics.p50_ms)}
                      </td>
                      <td className="py-2" onClick={(e) => e.stopPropagation()}>
                        <div className="flex items-center gap-1.5">
                          {canCancel && (
                            <button
                              type="button"
                              onClick={() => cancelRunMut.mutate(run.id)}
                              className="border border-rose-500/50 px-2 py-0.5 text-[11px] text-rose-300 hover:bg-rose-500/20"
                            >
                              Cancelar
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={() => syncGradesMut.mutate(run.id)}
                            className="border border-line-strong px-2 py-0.5 text-[11px] text-fg hover:border-accent hover:text-accent"
                          >
                            Sync notas
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Pane>

      {/* Selected run details, deferred evaluation & manual grading */}
      {detail && (
        <Pane
          title={`detalle y calificación · ${detail.run.id.slice(0, 8)}`}
          meta={`${detail.run.execution_status} / ${detail.run.evaluation_status}`}
          bodyClassName="space-y-4 p-3"
        >
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
            <div className="flex flex-wrap gap-4 text-[12px]">
              <span>
                Respondidas:{" "}
                <strong className="text-fg">
                  {detail.run.metrics.answered}/{detail.run.metrics.total_questions}
                </strong>
              </span>
              <span>
                Calificadas:{" "}
                <strong className="text-fg">
                  {detail.run.metrics.graded_questions} (pendientes:{" "}
                  {detail.run.metrics.pending_grading_questions})
                </strong>
              </span>
              <span>
                Precisión: <strong className="text-live">{fmtPct(detail.run.metrics.accuracy)}</strong>
              </span>
              <span>
                Nota:{" "}
                <strong className="text-fg">
                  {detail.run.metrics.total_score !== null && detail.run.metrics.max_score !== null
                    ? `${detail.run.metrics.total_score}/${detail.run.metrics.max_score}`
                    : "pendiente"}
                </strong>
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => syncGradesMut.mutate(detail.run.id)}
                className="border border-accent/60 px-2.5 py-1 text-[11px] text-accent hover:bg-accent hover:text-ink"
              >
                Sincronizar notas Moodle
              </button>
              <button
                type="button"
                onClick={() =>
                  triggerDownload(
                    `benchmark_${detail.run.id.slice(0, 8)}.json`,
                    JSON.stringify(detail, null, 2),
                    "application/json",
                  )
                }
                className="border border-line-strong px-2.5 py-1 text-[11px] text-fg hover:border-accent"
              >
                Exportar JSON
              </button>
              <button
                type="button"
                onClick={() =>
                  triggerDownload(
                    `benchmark_${detail.run.id.slice(0, 8)}.csv`,
                    resultsToCsv(detail),
                    "text/csv;charset=utf-8",
                  )
                }
                className="border border-line-strong px-2.5 py-1 text-[11px] text-fg hover:border-accent"
              >
                Exportar CSV
              </button>
            </div>
          </div>

          {/* Textual vs Visual & Latency breakdown */}
          <div className="grid gap-3 md:grid-cols-3 text-[12px]">
            <div className="border border-line bg-sunken p-2.5">
              <div className="text-[11px] uppercase text-muted">Preguntas textuales</div>
              <div className="mt-1 text-fg">
                Total: {detail.run.metrics.textual.total} · Precisión:{" "}
                <strong>{fmtPct(detail.run.metrics.textual.accuracy)}</strong>
              </div>
              <div className="text-[11px] text-muted">
                Inferencia prom: {fmtMs(detail.run.metrics.textual.avg_inference_ms)}
              </div>
            </div>
            <div className="border border-line bg-sunken p-2.5">
              <div className="text-[11px] uppercase text-muted">Preguntas visuales</div>
              <div className="mt-1 text-fg">
                Total: {detail.run.metrics.visual.total} · Precisión:{" "}
                <strong>{fmtPct(detail.run.metrics.visual.accuracy)}</strong>
              </div>
              <div className="text-[11px] text-muted">
                Imágenes: {detail.run.metrics.image_count} · Cache hits/misses:{" "}
                {detail.run.metrics.cache_hits}/{detail.run.metrics.cache_misses}
              </div>
            </div>
            <div className="border border-line bg-sunken p-2.5">
              <div className="text-[11px] uppercase text-muted">Latencias y consumo</div>
              <div className="mt-1 text-fg">
                p50 {fmtMs(detail.run.metrics.p50_ms)} · p95 {fmtMs(detail.run.metrics.p95_ms)} ·
                p99 {fmtMs(detail.run.metrics.p99_ms)}
              </div>
              <div className="text-[11px] text-muted">
                DOM {fmtMs(detail.run.metrics.avg_extraction_ms)} · Inf{" "}
                {fmtMs(detail.run.metrics.avg_inference_ms)} · MCP {detail.run.metrics.mcp_calls}
              </div>
            </div>
          </div>

          {/* Per-question persisted evidence & manual grading */}
          <div className="space-y-2">
            <div className="text-[11px] uppercase tracking-wider text-muted">
              Evidencias por pregunta y calificación manual (sin contar pendientes como erróneas)
            </div>
            {detail.results.map((res: BenchmarkQuestionResultView) => (
              <QuestionGradeCard
                key={res.id}
                result={res}
                saving={manualGradeMut.isPending}
                onSaveGrade={(correct, score, maxScore, note) =>
                  manualGradeMut.mutate({
                    runId: detail.run.id,
                    questionId: res.question_id,
                    correct,
                    score,
                    maxScore,
                    note,
                  })
                }
              />
            ))}
          </div>

          {/* Import manual answer keys JSON */}
          <div className="border-t border-line pt-3 space-y-2">
            <div className="text-[11px] uppercase tracking-wider text-muted">
              Importar claves de respuesta (JSON) — asocia por question_key / option_key
            </div>
            <textarea
              value={keysJson}
              onChange={(e) => setKeysJson(e.target.value)}
              rows={3}
              placeholder='[{"question_index": 0, "correct_option_ids": [1], "max_score": 1.0}]'
              aria-label="Claves de respuesta JSON"
              className="w-full border border-line-strong bg-sunken p-2 font-mono text-[11.5px] text-fg"
            />
            <button
              type="button"
              disabled={!keysJson.trim() || importKeysMut.isPending}
              onClick={() => importKeysMut.mutate({ runId: detail.run.id, raw: keysJson })}
              className="border border-accent px-3 py-1 text-[11.5px] font-semibold text-accent hover:bg-accent hover:text-ink disabled:opacity-50"
            >
              Importar respuestas correctas y recalcular
            </button>
          </div>
        </Pane>
      )}

      {/* Multi-model comparison */}
      <Pane title="comparación de modelos" meta={`${compareQuery.data?.items.length ?? 0}`} bodyClassName="p-3">
        {(compareQuery.data?.items.length ?? 0) === 0 ? (
          <p className="text-[12px] text-muted">Sin ejecuciones suficientes para comparar.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[12px]">
              <thead>
                <tr className="border-b border-line text-[11px] uppercase text-muted">
                  <th className="py-1.5 pr-3">Quiz</th>
                  <th className="py-1.5 pr-3">Modelo</th>
                  <th className="py-1.5 pr-3">Modo</th>
                  <th className="py-1.5 pr-3">Evaluación</th>
                  <th className="py-1.5 pr-3">Precisión</th>
                  <th className="py-1.5 pr-3">Textual</th>
                  <th className="py-1.5 pr-3">Visual</th>
                  <th className="py-1.5 pr-3">p50</th>
                  <th className="py-1.5">Tokens (in/out)</th>
                </tr>
              </thead>
              <tbody>
                {compareQuery.data!.items.map((row) => (
                  <tr key={row.run_id} className="border-b border-line/50">
                    <td className="py-1.5 pr-3 text-muted">#{row.quiz_id}</td>
                    <td className="py-1.5 pr-3 font-semibold text-fg">
                      {row.provider}/{row.model}
                    </td>
                    <td className="py-1.5 pr-3 text-muted">{row.mode}</td>
                    <td className="py-1.5 pr-3 text-muted">{row.evaluation_status}</td>
                    <td className="py-1.5 pr-3 tabular-nums text-live">{fmtPct(row.accuracy)}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{fmtPct(row.textual_accuracy)}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{fmtPct(row.visual_accuracy)}</td>
                    <td className="py-1.5 pr-3 tabular-nums text-muted">{fmtMs(row.p50_ms)}</td>
                    <td className="py-1.5 tabular-nums text-muted">
                      {row.input_tokens ?? "—"} / {row.output_tokens ?? "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Pane>
    </div>
  );
}

function QuestionGradeCard({
  result,
  saving,
  onSaveGrade,
}: {
  result: BenchmarkQuestionResultView;
  saving: boolean;
  onSaveGrade: (
    correct: boolean | null,
    score: number | null,
    maxScore: number | null,
    note?: string,
  ) => void;
}) {
  const [partialScore, setPartialScore] = useState(
    result.score !== null ? String(result.score) : "0.5",
  );
  const [maxScore, setMaxScore] = useState(
    result.max_score !== null ? String(result.max_score) : "1",
  );
  const [note, setNote] = useState(result.grading_note ?? "");

  const stemText =
    result.question?.content
      .map((b) => (b.type === "image" ? `[img:${b.asset_id ?? "inline"}]` : b.value))
      .join(" ") ?? result.question_id;

  const gradeBadge =
    result.correct === null && result.score === null
      ? "pendiente de calificación"
      : result.correct === true
        ? `correcta (${result.score ?? 1}/${result.max_score ?? 1})`
        : result.score && result.score > 0
          ? `parcial (${result.score}/${result.max_score ?? 1})`
          : `incorrecta (${result.score ?? 0}/${result.max_score ?? 1})`;

  return (
    <div className="border border-line bg-sunken p-2.5 text-[12px] space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="font-semibold text-fg">
          #{result.question_index + 1} · {result.question_type}
          {result.is_visual && (
            <span className="ml-2 border border-accent/40 px-1 text-[10px] text-accent">
              visual
            </span>
          )}
          <span className="ml-2 text-[11px] font-normal text-faint">
            key:{result.question_key.slice(0, 10)}
          </span>
        </div>
        <div className="flex items-center gap-2 text-[11px]">
          <span className="text-muted">{result.status}</span>
          <span className="border border-line-strong px-1.5 py-0.5 text-fg">{gradeBadge}</span>
        </div>
      </div>

      <p className="text-fg/90 whitespace-pre-wrap">{stemText}</p>

      <div className="text-[11px] text-muted space-y-0.5">
        <div>
          Respuesta IA:{" "}
          <span className="text-fg">
            {result.selected.length > 0
              ? `opciones ${JSON.stringify(result.selected)}`
              : result.answer_text || JSON.stringify(result.answer_fields) || "—"}
          </span>
        </div>
        {result.raw_response && (
          <div className="truncate text-faint">Raw: {result.raw_response}</div>
        )}
        {result.error_message && (
          <div className="text-rose-300">Error: {result.error_message}</div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-line/60">
        <button
          type="button"
          disabled={saving}
          onClick={() => onSaveGrade(true, Number(maxScore) || 1, Number(maxScore) || 1, note)}
          className="border border-live/50 px-2 py-0.5 text-[11px] text-live hover:bg-live/20"
        >
          ✓ Correcta
        </button>
        <button
          type="button"
          disabled={saving}
          onClick={() => onSaveGrade(false, 0, Number(maxScore) || 1, note)}
          className="border border-rose-500/50 px-2 py-0.5 text-[11px] text-rose-300 hover:bg-rose-500/20"
        >
          ✗ Incorrecta
        </button>
        <input
          type="number"
          step="0.1"
          min={0}
          value={partialScore}
          onChange={(e) => setPartialScore(e.target.value)}
          aria-label={`Puntaje parcial ${result.question_id}`}
          className="w-16 border border-line-strong bg-ink px-1.5 py-0.5 text-[11px] text-fg"
        />
        <span className="text-[11px] text-muted">/</span>
        <input
          type="number"
          step="0.1"
          min={0.1}
          value={maxScore}
          onChange={(e) => setMaxScore(e.target.value)}
          aria-label={`Puntaje máximo ${result.question_id}`}
          className="w-16 border border-line-strong bg-ink px-1.5 py-0.5 text-[11px] text-fg"
        />
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Nota de calificación..."
          className="min-w-36 flex-1 border border-line-strong bg-ink px-2 py-0.5 text-[11px] text-fg"
        />
        <button
          type="button"
          disabled={saving}
          onClick={() => {
            const sc = Number(partialScore);
            const mx = Number(maxScore) || 1;
            onSaveGrade(sc >= mx, sc, mx, note);
          }}
          className="border border-accent/60 px-2 py-0.5 text-[11px] text-accent hover:bg-accent hover:text-ink"
        >
          Guardar nota
        </button>
      </div>
    </div>
  );
}
