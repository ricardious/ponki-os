"""Benchmark control-plane business logic (ADR-0027)."""

from collections.abc import Sequence
from contextlib import suppress
from urllib.parse import urlparse
from uuid import UUID

from ponki_api.errors import ApiError
from ponki_api.repositories.errors import InvalidJobTransitionError, NotFoundError
from ponki_api.repositories.interfaces import Repositories
from ponki_api.repositories.records import (
    BenchmarkAttemptRecord,
    BenchmarkEventRow,
    BenchmarkQuestionRow,
    BenchmarkResultRow,
    BenchmarkRunRecord,
    BenchmarkTargetRecord,
    BenchmarkUserDefaultsRecord,
    NewJob,
    WorkerIdentity,
)
from ponki_contracts.benchmark_eval import (
    compute_metrics,
    derive_evaluation_status,
    grade_result_with_key,
)
from ponki_contracts.benchmarks import (
    AIProviderName,
    BenchmarkAttemptView,
    BenchmarkCancelRequest,
    BenchmarkCompareResponse,
    BenchmarkComparisonRow,
    BenchmarkCreateRequest,
    BenchmarkEventListResponse,
    BenchmarkEventView,
    BenchmarkExecutionConfig,
    BenchmarkJobPayload,
    BenchmarkMetricsConfig,
    BenchmarkMetricsSummary,
    BenchmarkMode,
    BenchmarkMultimodalConfig,
    BenchmarkProgress,
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultView,
    BenchmarkResolveUrlRequest,
    BenchmarkResolveUrlResponse,
    BenchmarkResultsResponse,
    BenchmarkRunListResponse,
    BenchmarkRunView,
    BenchmarkSyncGradesPayload,
    BenchmarkSyncGradesRequest,
    BenchmarkSyncGradesResponse,
    BenchmarkTargetCreateRequest,
    BenchmarkTargetListResponse,
    BenchmarkTargetStatusUpdateRequest,
    BenchmarkTargetView,
    BenchmarkUserDefaults,
    BenchmarkUserDefaultsUpdateRequest,
    BenchmarkWorkerSyncAck,
    BenchmarkWorkerSyncRequest,
    ContentBlock,
    EvaluationStatus,
    ExecutionStatus,
    ManualAnswerKeyImportRequest,
    ManualGradeUpdateRequest,
    QuestionOption,
)
from ponki_contracts.errors import ErrorCode
from ponki_contracts.jobs import JOB_HANDLERS, JobType
from ponki_contracts.moodle_url import (
    MoodleQuizPageKind,
    MoodleUrlError,
    parse_moodle_quiz_url,
    select_target_for_url,
)


def _target_view(rec: BenchmarkTargetRecord) -> BenchmarkTargetView:
    return BenchmarkTargetView(
        id=rec.id,
        slug=rec.slug,
        label=rec.label,
        base_url=rec.base_url,
        allowed_hosts=list(rec.allowed_hosts),
        auth_mode=rec.auth_mode,
        worker_id=rec.worker_id,
        account_label=rec.account_label,
        is_default=rec.is_default,
        connection_status=rec.connection_status,
        status_detail=rec.status_detail,
        last_verified_at=rec.last_verified_at,
        enabled=rec.enabled,
        notes=rec.notes,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _run_view(rec: BenchmarkRunRecord) -> BenchmarkRunView:
    progress = (
        BenchmarkProgress.model_validate(rec.progress) if rec.progress else BenchmarkProgress()
    )
    metrics = (
        BenchmarkMetricsSummary.model_validate(rec.metrics)
        if rec.metrics
        else BenchmarkMetricsSummary(
            provider=rec.provider,
            model=rec.model,
            mode=rec.mode.value,
            engine=rec.engine.value,
        )
    )
    return BenchmarkRunView(
        id=rec.id,
        job_id=rec.job_id,
        target_id=rec.target_id,
        target_slug=rec.target_slug,
        quiz_id=rec.quiz_id,
        mode=rec.mode,
        engine=rec.engine,
        provider=rec.provider,
        model=rec.model,
        config=dict(rec.config),
        execution_status=rec.execution_status,
        evaluation_status=rec.evaluation_status,
        progress=progress,
        metrics=metrics,
        error_message=rec.error_message,
        started_at=rec.started_at,
        finished_at=rec.finished_at,
        graded_at=rec.graded_at,
        created_at=rec.created_at,
        updated_at=rec.updated_at,
    )


def _attempt_view(rec: BenchmarkAttemptRecord) -> BenchmarkAttemptView:
    return BenchmarkAttemptView(
        id=rec.id,
        run_id=rec.run_id,
        attempt_number=rec.attempt_number,
        moodle_attempt_id=rec.moodle_attempt_id,
        execution_status=rec.execution_status,
        evaluation_status=rec.evaluation_status,
        raw_score=rec.raw_score,
        max_score=rec.max_score,
        started_at=rec.started_at,
        finished_at=rec.finished_at,
        graded_at=rec.graded_at,
    )


def _question_view(rec: BenchmarkQuestionRow) -> BenchmarkQuestionRecord:
    return BenchmarkQuestionRecord(
        question_id=rec.question_id,
        question_key=rec.question_key,
        question_index=rec.question_index,
        question_type=rec.question_type,
        content=[ContentBlock.model_validate(b) for b in rec.content],
        options=[QuestionOption.model_validate(o) for o in rec.options],
        has_images=rec.has_images,
        remaining_ms=rec.remaining_ms,
        metadata=dict(rec.metadata),
    )


def _result_view(
    rec: BenchmarkResultRow, question_map: dict[str, BenchmarkQuestionRecord] | None = None
) -> BenchmarkQuestionResultView:
    return BenchmarkQuestionResultView(
        id=rec.id,
        run_id=rec.run_id,
        attempt_id=rec.attempt_id,
        question_id=rec.question_id,
        question_key=rec.question_key,
        question_index=rec.question_index,
        question_type=rec.question_type,
        is_visual=rec.is_visual,
        provider=rec.provider,
        model=rec.model,
        question=question_map.get(rec.question_id) if question_map else None,
        raw_response=rec.raw_response,
        selected=list(rec.selected),
        selected_option_keys=list(rec.selected_option_keys),
        answer_text=rec.answer_text,
        answer_fields=dict(rec.answer_fields),
        extraction_ms=rec.extraction_ms,
        download_ms=rec.download_ms,
        processing_ms=rec.processing_ms,
        serialization_ms=rec.serialization_ms,
        prompt_build_ms=rec.prompt_build_ms,
        inference_ms=rec.inference_ms,
        validation_ms=rec.validation_ms,
        submission_ms=rec.submission_ms,
        total_ms=rec.total_ms,
        status=rec.status,
        error_code=rec.error_code,
        error_message=rec.error_message,
        input_tokens=rec.input_tokens,
        output_tokens=rec.output_tokens,
        image_tokens=rec.image_tokens,
        estimated_cost_usd=rec.estimated_cost_usd,
        cost_source=rec.cost_source,
        mcp_calls=rec.mcp_calls,
        image_count=rec.image_count,
        image_bytes=rec.image_bytes,
        cache_hits=rec.cache_hits,
        cache_misses=rec.cache_misses,
        correct=rec.correct,
        score=rec.score,
        max_score=rec.max_score,
        correct_answer=rec.correct_answer,
        grading_source=rec.grading_source,
        grading_note=rec.grading_note,
        graded_at=rec.graded_at,
    )


def _event_view(rec: BenchmarkEventRow) -> BenchmarkEventView:
    return BenchmarkEventView(
        id=rec.id,
        run_id=rec.run_id,
        event_uid=rec.event_uid,
        event_type=rec.event_type,
        payload=dict(rec.payload),
        created_at=rec.created_at,
    )


# ---------------------------------------------------------------- targets


async def register_target(
    repos: Repositories, *, user_id: UUID, request: BenchmarkTargetCreateRequest
) -> BenchmarkTargetView:
    host = (urlparse(request.base_url).hostname or "").lower()
    hosts = sorted({h.lower() for h in [*request.allowed_hosts, host] if h})
    rec = await repos.benchmarks.upsert_target(
        user_id=user_id,
        slug=request.slug,
        label=request.label,
        base_url=request.base_url,
        allowed_hosts=hosts,
        auth_mode=request.auth_mode,
        enabled=request.enabled,
        notes=request.notes,
        worker_id=request.worker_id,
        account_label=request.account_label,
        is_default=request.is_default,
    )
    return _target_view(rec)


async def list_targets(repos: Repositories, *, user_id: UUID) -> BenchmarkTargetListResponse:
    items = await repos.benchmarks.list_targets(user_id=user_id)
    return BenchmarkTargetListResponse(items=[_target_view(t) for t in items])


async def update_target_status(
    repos: Repositories,
    *,
    user_id: UUID,
    slug: str,
    request: BenchmarkTargetStatusUpdateRequest,
) -> BenchmarkTargetView:
    rec = await repos.benchmarks.update_target_status(
        slug,
        user_id=user_id,
        connection_status=request.connection_status,
        status_detail=request.status_detail,
        last_verified_at=request.last_verified_at,
    )
    return _target_view(rec)


def _defaults_view(rec: BenchmarkUserDefaultsRecord | None) -> BenchmarkUserDefaults:
    if rec is None:
        return BenchmarkUserDefaults()
    cfg = rec.config or {}
    execution = (
        BenchmarkExecutionConfig.model_validate(cfg["execution"])
        if isinstance(cfg.get("execution"), dict)
        else BenchmarkExecutionConfig()
    )
    multimodal = (
        BenchmarkMultimodalConfig.model_validate(cfg["multimodal"])
        if isinstance(cfg.get("multimodal"), dict)
        else BenchmarkMultimodalConfig()
    )
    metrics = (
        BenchmarkMetricsConfig.model_validate(cfg["metrics"])
        if isinstance(cfg.get("metrics"), dict)
        else BenchmarkMetricsConfig()
    )
    return BenchmarkUserDefaults(
        default_target=rec.default_target,
        mode=rec.mode,
        engine=rec.engine,
        provider=AIProviderName(rec.provider),
        model=rec.model,
        execution=execution,
        multimodal=multimodal,
        metrics=metrics,
        updated_at=rec.updated_at,
    )


async def get_user_defaults(repos: Repositories, *, user_id: UUID) -> BenchmarkUserDefaults:
    rec = await repos.benchmarks.get_user_defaults(user_id=user_id)
    return _defaults_view(rec)


async def update_user_defaults(
    repos: Repositories, *, user_id: UUID, request: BenchmarkUserDefaultsUpdateRequest
) -> BenchmarkUserDefaults:
    if request.default_target is not None:
        target = await repos.benchmarks.get_target_by_slug(request.default_target, user_id=user_id)
        if target is None or not target.enabled:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                f"default Moodle target {request.default_target!r} is not registered or disabled",
            )
    config = {
        "execution": request.execution.model_dump(mode="json"),
        "multimodal": request.multimodal.model_dump(mode="json"),
        "metrics": request.metrics.model_dump(mode="json"),
    }
    rec = await repos.benchmarks.upsert_user_defaults(
        user_id=user_id,
        default_target=request.default_target,
        mode=request.mode,
        engine=request.engine,
        provider=request.provider.value,
        model=request.model,
        config=config,
    )
    return _defaults_view(rec)


async def resolve_moodle_url(
    repos: Repositories, *, user_id: UUID, request: BenchmarkResolveUrlRequest
) -> BenchmarkResolveUrlResponse:
    try:
        parsed = parse_moodle_quiz_url(request.url)
    except MoodleUrlError as exc:
        raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from None

    defaults = await get_user_defaults(repos, user_id=user_id)
    targets = await repos.benchmarks.list_targets(user_id=user_id)
    selected, enabled_candidates, disabled_candidates = select_target_for_url(
        parsed, targets, preferred_slug=defaults.default_target
    )
    if selected is None and len(enabled_candidates) > 1:
        names = ", ".join(t.slug for t in enabled_candidates)
        return BenchmarkResolveUrlResponse(
            parsed=parsed,
            registered=True,
            target=None,
            matching_targets=[_target_view(t) for t in enabled_candidates],
            requires_account_selection=True,
            recommended_action="select_account",
            existing_run_id=None,
            message=(
                f"Hay {len(enabled_candidates)} cuentas registradas para '{parsed.host}' "
                f"({names}). Selecciona una o marca una como predeterminada."
            ),
        )
    if selected is None:
        if disabled_candidates:
            disabled_match = disabled_candidates[0]
            msg = (
                f"La instancia Moodle '{disabled_match.slug}' ({parsed.host}) está deshabilitada. "
                "Habilítala antes de ejecutar benchmarks."
            )
        else:
            msg = (
                f"El dominio '{parsed.host}' no está registrado como conexión Moodle autorizada. "
                "Registra primero la instancia en 'Conexiones Moodle' o con "
                "`ponki benchmark targets add`."
            )
        return BenchmarkResolveUrlResponse(
            parsed=parsed,
            registered=False,
            target=None,
            matching_targets=[],
            requires_account_selection=False,
            recommended_action="register_target",
            existing_run_id=None,
            message=msg,
        )
    enabled_match = selected

    existing_run_id: UUID | None = None
    if parsed.attempt_id:
        prior = await repos.benchmarks.find_run_by_moodle_attempt(
            user_id=user_id,
            target_id=enabled_match.id,
            moodle_attempt_id=parsed.attempt_id,
        )
        if prior is not None:
            existing_run_id = prior.id
    if existing_run_id is None and parsed.quiz_id:
        recent = await repos.benchmarks.list_runs(
            user_id=user_id,
            target_slug=enabled_match.slug,
            quiz_id=parsed.quiz_id,
            limit=1,
        )
        if recent:
            existing_run_id = recent[0].id

    if parsed.page_kind is MoodleQuizPageKind.REVIEW:
        action = "sync_grades"
        msg = (
            f"Enlace de revisión detectado en '{enabled_match.slug}' "
            f"(intento {parsed.attempt_id or '—'}). "
            "Puedes sincronizar calificaciones sin volver a ejecutar el cuestionario."
        )
    elif parsed.page_kind in (MoodleQuizPageKind.ATTEMPT, MoodleQuizPageKind.SUMMARY):
        action = "resume"
        msg = (
            f"Enlace de intento existente ({parsed.attempt_id or '—'}) en '{enabled_match.slug}'. "
            "Se reanudará el intento autorizado reutilizando tu sesión."
        )
    else:
        action = "run"
        msg = (
            f"Enlace de cuestionario {parsed.quiz_id or '—'} reconocido en '{enabled_match.slug}'."
        )

    return BenchmarkResolveUrlResponse(
        parsed=parsed,
        registered=True,
        target=_target_view(enabled_match),
        matching_targets=[_target_view(t) for t in enabled_candidates],
        requires_account_selection=False,
        recommended_action=action,  # type: ignore[arg-type]
        existing_run_id=existing_run_id,
        message=msg,
    )


# ---------------------------------------------------------------- runs


async def create_benchmark(
    repos: Repositories, *, user_id: UUID, request: BenchmarkCreateRequest
) -> BenchmarkRunView:
    defaults = await get_user_defaults(repos, user_id=user_id)

    target: BenchmarkTargetRecord | None = None
    quiz_id = request.quiz_id
    source_url: str | None = None
    moodle_attempt_id = request.moodle_attempt_id
    start_page: int | None = None

    if request.moodle_url is not None:
        try:
            parsed = parse_moodle_quiz_url(request.moodle_url)
        except MoodleUrlError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, str(exc)) from None
        source_url = parsed.normalized_url
        targets = await repos.benchmarks.list_targets(user_id=user_id)
        preferred = request.target or defaults.default_target
        selected, enabled_candidates, disabled_candidates = select_target_for_url(
            parsed, targets, preferred_slug=preferred
        )
        if selected is None and len(enabled_candidates) > 1:
            if request.target is not None:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    f"target {request.target!r} does not match moodle_url host {parsed.host!r}",
                )
            names = ", ".join(t.slug for t in enabled_candidates)
            raise ApiError(
                ErrorCode.CONFLICT,
                f"multiple Moodle accounts registered for {parsed.host!r} ({names}); "
                "select a target or mark one as default",
            )
        if selected is None:
            if disabled_candidates:
                raise ApiError(
                    ErrorCode.NOT_FOUND,
                    f"authorized Moodle target {disabled_candidates[0].slug!r} "
                    f"({parsed.host}) is disabled",
                )
            raise ApiError(
                ErrorCode.NOT_FOUND,
                f"Moodle domain {parsed.host!r} is not registered; "
                "register an authorized Moodle connection first",
            )
        if request.target is not None and request.target != selected.slug:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                f"moodle_url belongs to target {selected.slug!r}, not {request.target!r}",
            )
        target = selected
        if parsed.attempt_id and moodle_attempt_id is None:
            moodle_attempt_id = parsed.attempt_id
        if parsed.page is not None:
            start_page = parsed.page
        if quiz_id is None:
            if parsed.quiz_id is not None:
                quiz_id = parsed.quiz_id
            elif moodle_attempt_id is not None:
                prior = await repos.benchmarks.find_run_by_moodle_attempt(
                    user_id=user_id,
                    target_id=target.id,
                    moodle_attempt_id=moodle_attempt_id,
                )
                quiz_id = prior.quiz_id if prior is not None else f"attempt-{moodle_attempt_id}"
            else:
                raise ApiError(
                    ErrorCode.VALIDATION_ERROR,
                    "could not determine quiz_id from moodle_url",
                )
    else:
        slug = request.target or defaults.default_target
        if not slug:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "target slug or moodle_url is required")
        target = await repos.benchmarks.get_target_by_slug(slug, user_id=user_id)
        if target is None or not target.enabled:
            raise ApiError(
                ErrorCode.NOT_FOUND,
                f"authorized Moodle target {slug!r} is not registered or disabled",
            )
        if not quiz_id:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "quiz_id or moodle_url is required")

    mode = request.mode or defaults.mode
    engine = request.engine or defaults.engine
    provider = request.provider or defaults.provider
    model = request.model or defaults.model
    execution = request.execution or defaults.execution
    multimodal = request.multimodal or defaults.multimodal
    metrics = request.metrics or defaults.metrics

    config: dict[str, object] = {
        "execution": execution.model_dump(mode="json"),
        "multimodal": multimodal.model_dump(mode="json"),
        "metrics": metrics.model_dump(mode="json"),
    }
    if source_url is not None:
        config["source_url"] = source_url
    if moodle_attempt_id is not None:
        config["requested_attempt_id"] = moodle_attempt_id
    if start_page is not None:
        config["start_page"] = start_page

    run = await repos.benchmarks.create_run(
        user_id=user_id,
        target_id=target.id,
        target_slug=target.slug,
        quiz_id=quiz_id,
        mode=mode,
        engine=engine,
        provider=provider.value,
        model=model,
        config=config,
    )
    payload = BenchmarkJobPayload(
        benchmark_run_id=run.id,
        target=target.slug,
        quiz_id=quiz_id,
        source_url=source_url,
        moodle_attempt_id=moodle_attempt_id,
        start_page=start_page,
        mode=mode,
        engine=engine,
        provider=provider,
        model=model,
        execution=execution,
        multimodal=multimodal,
        metrics=metrics,
    )
    spec = JOB_HANDLERS[JobType.BENCHMARK_MOODLE]
    outcome = await repos.jobs.create(
        NewJob(
            user_id=user_id,
            type=JobType.BENCHMARK_MOODLE,
            payload=payload.model_dump(mode="json"),
            required_capabilities=spec.required_capabilities,
            priority=request.priority,
            max_attempts=1,
            scheduled_at=None,
            deadline_at=None,
            idempotency_key=request.idempotency_key,
        )
    )
    run = await repos.benchmarks.attach_job(run.id, user_id=user_id, job_id=outcome.job.id)
    return _run_view(run)


async def list_benchmarks(
    repos: Repositories,
    *,
    user_id: UUID,
    target_slug: str | None = None,
    quiz_id: str | None = None,
    mode: BenchmarkMode | None = None,
    provider: str | None = None,
    execution_status: ExecutionStatus | None = None,
    evaluation_status: EvaluationStatus | None = None,
    limit: int = 50,
) -> BenchmarkRunListResponse:
    rows = await repos.benchmarks.list_runs(
        user_id=user_id,
        target_slug=target_slug,
        quiz_id=quiz_id,
        mode=mode,
        provider=provider,
        execution_status=execution_status,
        evaluation_status=evaluation_status,
        limit=limit,
    )
    return BenchmarkRunListResponse(items=[_run_view(r) for r in rows])


async def get_benchmark(
    repos: Repositories, *, user_id: UUID, benchmark_id: UUID
) -> BenchmarkRunView:
    row = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if row is None:
        raise NotFoundError("benchmark run not found")
    return _run_view(row)


async def cancel_benchmark(
    repos: Repositories,
    *,
    user_id: UUID,
    benchmark_id: UUID,
    request: BenchmarkCancelRequest | None,
) -> BenchmarkRunView:
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    reason = request.reason if request else None
    if run.job_id is not None:
        with suppress(NotFoundError, InvalidJobTransitionError):
            await repos.jobs.cancel(run.job_id, user_id=user_id, reason=reason)
    cancelled = await repos.benchmarks.cancel_run(benchmark_id, user_id=user_id, reason=reason)
    return _run_view(cancelled)


async def get_benchmark_results(
    repos: Repositories, *, user_id: UUID, benchmark_id: UUID
) -> BenchmarkResultsResponse:
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    attempts = await repos.benchmarks.list_attempts(benchmark_id, user_id=user_id)
    questions = [
        _question_view(q)
        for q in await repos.benchmarks.list_questions(benchmark_id, user_id=user_id)
    ]
    q_map = {q.question_id: q for q in questions}
    results = [
        _result_view(r, q_map)
        for r in await repos.benchmarks.list_results(benchmark_id, user_id=user_id)
    ]
    return BenchmarkResultsResponse(
        run=_run_view(run),
        attempts=[_attempt_view(a) for a in attempts],
        questions=questions,
        results=results,
    )


async def get_benchmark_events(
    repos: Repositories, *, user_id: UUID, benchmark_id: UUID, limit: int = 200
) -> BenchmarkEventListResponse:
    rows = await repos.benchmarks.list_events(benchmark_id, user_id=user_id, limit=limit)
    return BenchmarkEventListResponse(items=[_event_view(e) for e in rows])


async def get_benchmark_metrics(
    repos: Repositories, *, user_id: UUID, benchmark_id: UUID
) -> BenchmarkMetricsSummary:
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    results = [
        _result_view(r) for r in await repos.benchmarks.list_results(benchmark_id, user_id=user_id)
    ]
    if results:
        return compute_metrics(
            results,
            base={
                **run.metrics,
                "provider": run.provider,
                "model": run.model,
                "mode": run.mode.value,
                "engine": run.engine.value,
            },
        )
    return _run_view(run).metrics


async def compare_benchmarks(
    repos: Repositories,
    *,
    user_id: UUID,
    quiz_id: str | None = None,
    target_slug: str | None = None,
    limit: int = 50,
) -> BenchmarkCompareResponse:
    runs = await repos.benchmarks.list_runs(
        user_id=user_id, target_slug=target_slug, quiz_id=quiz_id, limit=limit
    )
    rows: list[BenchmarkComparisonRow] = []
    for rec in runs:
        view = _run_view(rec)
        m = view.metrics
        rows.append(
            BenchmarkComparisonRow(
                run_id=view.id,
                target_slug=view.target_slug,
                quiz_id=view.quiz_id,
                mode=view.mode,
                provider=view.provider,
                model=view.model,
                execution_status=view.execution_status,
                evaluation_status=view.evaluation_status,
                accuracy=m.accuracy,
                score_pct=m.score_pct,
                total_score=m.total_score,
                max_score=m.max_score,
                avg_inference_ms=m.avg_inference_ms,
                p50_ms=m.p50_ms,
                p95_ms=m.p95_ms,
                textual_accuracy=m.textual.accuracy,
                visual_accuracy=m.visual.accuracy,
                input_tokens=m.input_tokens,
                output_tokens=m.output_tokens,
                estimated_cost_usd=m.estimated_cost_usd,
                created_at=view.created_at,
            )
        )
    return BenchmarkCompareResponse(items=rows)


# ---------------------------------------------------------------- deferred evaluation


async def request_grade_sync(
    repos: Repositories,
    *,
    user_id: UUID,
    benchmark_id: UUID,
    request: BenchmarkSyncGradesRequest | None,
) -> BenchmarkSyncGradesResponse:
    """Queue an independent worker job to fetch Moodle grades without re-running the quiz."""
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    moodle_attempt_id = request.moodle_attempt_id if request else None
    if moodle_attempt_id is None:
        attempts = await repos.benchmarks.list_attempts(benchmark_id, user_id=user_id)
        for att in reversed(attempts):
            if att.moodle_attempt_id:
                moodle_attempt_id = att.moodle_attempt_id
                break
    payload = BenchmarkSyncGradesPayload(
        benchmark_run_id=run.id,
        target=run.target_slug,
        quiz_id=run.quiz_id,
        moodle_attempt_id=moodle_attempt_id,
    )
    spec = JOB_HANDLERS[JobType.BENCHMARK_SYNC_GRADES]
    outcome = await repos.jobs.create(
        NewJob(
            user_id=user_id,
            type=JobType.BENCHMARK_SYNC_GRADES,
            payload=payload.model_dump(mode="json"),
            required_capabilities=spec.required_capabilities,
            priority=60,
            max_attempts=3,
            scheduled_at=None,
            deadline_at=None,
            idempotency_key=None,
        )
    )
    return BenchmarkSyncGradesResponse(
        run_id=run.id, job_id=outcome.job.id, status=outcome.job.status.value
    )


async def import_answer_keys(
    repos: Repositories,
    *,
    user_id: UUID,
    benchmark_id: UUID,
    request: ManualAnswerKeyImportRequest,
) -> BenchmarkResultsResponse:
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    rows = await repos.benchmarks.list_results(benchmark_id, user_id=user_id)
    views = [_result_view(r) for r in rows]

    by_key = {v.question_key: v for v in views}
    by_id = {v.question_id: v for v in views}
    by_idx = {v.question_index: v for v in views}

    updates: list[dict[str, object]] = []
    updated_map: dict[str, BenchmarkQuestionResultView] = {v.question_id: v for v in views}

    for entry in request.entries:
        target_res: BenchmarkQuestionResultView | None = None
        if entry.question_key and entry.question_key in by_key:
            target_res = by_key[entry.question_key]
        elif entry.question_id and entry.question_id in by_id:
            target_res = by_id[entry.question_id]
        elif entry.question_index is not None and entry.question_index in by_idx:
            target_res = by_idx[entry.question_index]
        if target_res is None:
            continue
        correct, score, max_score, canonical = grade_result_with_key(target_res, entry)
        updates.append(
            {
                "question_id": target_res.question_id,
                "correct": correct,
                "score": score,
                "max_score": max_score,
                "correct_answer": canonical,
                "note": entry.note,
            }
        )
        updated_map[target_res.question_id] = target_res.model_copy(
            update={
                "correct": correct,
                "score": score,
                "max_score": max_score,
                "correct_answer": canonical,
                "grading_source": request.source,
                "grading_note": entry.note,
            }
        )

    recalculated_views: Sequence[BenchmarkQuestionResultView] = [
        updated_map[v.question_id] for v in views
    ]
    eval_status = derive_evaluation_status(recalculated_views, current=run.evaluation_status)
    metrics = compute_metrics(
        recalculated_views,
        base={
            **run.metrics,
            "provider": run.provider,
            "model": run.model,
            "mode": run.mode.value,
            "engine": run.engine.value,
        },
    )
    await repos.benchmarks.apply_grades(
        benchmark_id,
        user_id=user_id,
        updates=updates,
        source=request.source,
        evaluation_status=eval_status,
        metrics=metrics.model_dump(mode="json"),
    )
    return await get_benchmark_results(repos, user_id=user_id, benchmark_id=benchmark_id)


async def apply_manual_grades(
    repos: Repositories,
    *,
    user_id: UUID,
    benchmark_id: UUID,
    request: ManualGradeUpdateRequest,
) -> BenchmarkResultsResponse:
    run = await repos.benchmarks.get_run(benchmark_id, user_id=user_id)
    if run is None:
        raise NotFoundError("benchmark run not found")
    rows = await repos.benchmarks.list_results(benchmark_id, user_id=user_id)
    views = [_result_view(r) for r in rows]
    updated_map = {v.question_id: v for v in views}

    updates: list[dict[str, object]] = []
    for grade in request.grades:
        existing = updated_map.get(grade.question_id)
        if existing is None:
            continue
        max_score = grade.max_score if grade.max_score is not None else existing.max_score
        score = grade.score
        correct = grade.correct
        if score is None and correct is not None and max_score is not None:
            score = max_score if correct else 0.0
        if correct is None and score is not None and max_score is not None and max_score > 0:
            correct = score >= max_score - 1e-9
        updates.append(
            {
                "question_id": grade.question_id,
                "correct": correct,
                "score": score,
                "max_score": max_score,
                "correct_answer": grade.correct_answer,
                "note": grade.note,
            }
        )
        updated_map[grade.question_id] = existing.model_copy(
            update={
                "correct": correct,
                "score": score,
                "max_score": max_score,
                "correct_answer": (
                    grade.correct_answer
                    if grade.correct_answer is not None
                    else existing.correct_answer
                ),
                "grading_source": request.source,
                "grading_note": grade.note if grade.note is not None else existing.grading_note,
            }
        )

    recalculated_views = [updated_map[v.question_id] for v in views]
    eval_status = request.evaluation_status or derive_evaluation_status(
        recalculated_views, current=run.evaluation_status
    )
    metrics = compute_metrics(
        recalculated_views,
        base={
            **run.metrics,
            "provider": run.provider,
            "model": run.model,
            "mode": run.mode.value,
            "engine": run.engine.value,
        },
    )
    await repos.benchmarks.apply_grades(
        benchmark_id,
        user_id=user_id,
        updates=updates,
        source=request.source,
        evaluation_status=eval_status,
        metrics=metrics.model_dump(mode="json"),
    )
    return await get_benchmark_results(repos, user_id=user_id, benchmark_id=benchmark_id)


# ---------------------------------------------------------------- worker sync


async def worker_sync_benchmark(
    repos: Repositories,
    *,
    identity: WorkerIdentity,
    benchmark_id: UUID,
    request: BenchmarkWorkerSyncRequest,
) -> BenchmarkWorkerSyncAck:
    run, q_count, r_count, e_count = await repos.benchmarks.worker_sync(
        benchmark_id,
        user_id=identity.user_id,
        attempt_number=request.attempt_number,
        moodle_attempt_id=request.moodle_attempt_id,
        execution_status=request.execution_status,
        evaluation_status=request.evaluation_status,
        progress=request.progress,
        metrics=request.metrics,
        error_message=request.error_message,
        questions=request.questions,
        results=request.results,
        events=request.events,
        raw_score=request.raw_score,
        max_score=request.max_score,
    )
    # Recompute authoritative aggregate metrics whenever results are synced.
    if r_count > 0:
        rows = await repos.benchmarks.list_results(benchmark_id, user_id=identity.user_id)
        views = [_result_view(r) for r in rows]
        eval_status = request.evaluation_status or derive_evaluation_status(
            views, current=run.evaluation_status
        )
        metrics = compute_metrics(
            views,
            base={
                **(request.metrics or run.metrics),
                "provider": run.provider,
                "model": run.model,
                "mode": run.mode.value,
                "engine": run.engine.value,
            },
        )
        run, _, _, _ = await repos.benchmarks.worker_sync(
            benchmark_id,
            user_id=identity.user_id,
            attempt_number=request.attempt_number,
            moodle_attempt_id=None,
            execution_status=None,
            evaluation_status=eval_status,
            progress=None,
            metrics=metrics.model_dump(mode="json"),
            error_message=None,
            questions=(),
            results=(),
            events=(),
            raw_score=None,
            max_score=None,
        )
    return BenchmarkWorkerSyncAck(
        run_id=run.id,
        execution_status=run.execution_status,
        evaluation_status=run.evaluation_status,
        synced_questions=q_count,
        synced_results=r_count,
        synced_events=e_count,
    )
