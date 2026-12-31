"""Unified QuizRunner orchestrating Direct, MCP & Browser modes + Deferred Grade Sync."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ponki_contracts.quiz_eval import compute_metrics
from ponki_contracts.quizzes import (
    AIProviderName,
    EvaluationStatus,
    ExecutionStatus,
    MoodleConnectionStatus,
    QuizJobPayload,
    QuizJobResult,
    QuizMode,
    QuizQuestionRecord,
    QuizQuestionResultIn,
    QuizSyncGradesPayload,
)
from ponki_worker import __version__
from ponki_worker.agents.base import AgentPaths
from ponki_worker.integrations.moodle.browser import PersistentBrowserService
from ponki_worker.integrations.moodle.client import MoodleClient
from ponki_worker.integrations.moodle.connections import (
    MoodleConnectionManager,
    StatusReportCallback,
)
from ponki_worker.integrations.moodle.errors import (
    MoodleError,
    MoodleManualAuthRequiredError,
    MoodleQuizPasswordRequiredError,
    connection_status_for_error,
)
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore
from ponki_worker.integrations.moodle.transports.base import MoodleTransport
from ponki_worker.integrations.moodle.vision import ocr_bytes
from ponki_worker.multimodal.cache import MediaCache
from ponki_worker.providers.base import AIProvider, ProviderConfigStore
from ponki_worker.providers.codex import CodexProvider
from ponki_worker.providers.ollama import OllamaProvider
from ponki_worker.providers.openai import OpenAIProvider
from ponki_worker.providers.opencode import OpenCodeProvider
from ponki_worker.quizzes.browser_runner import BrowserQuizRunner
from ponki_worker.quizzes.direct_runner import (
    DirectQuizRunner,
    ModeRunOutcome,
    make_event_uid,
)
from ponki_worker.quizzes.evaluator import reconcile_moodle_review
from ponki_worker.quizzes.mcp_runner import MCPQuizRunner
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.quizzes.timer import QuizTimer
from ponki_worker.storage.outbox import OutboxStore, SyncCallback

NotifyCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


class QuizRunner:
    """Executes authorized Moodle AI quizzes locally with durable persistence & outbox sync.

    Guarantees:
    - ``try/finally`` cleanup of browser sessions, AI providers, and HTTP clients.
    - Complete separation of execution and deferred evaluation (never waits for Moodle grades).
    - Independent ``sync_deferred_grades()`` operation consuming zero AI tokens.
    - Independent notifications for ``execution_finished`` and ``evaluation_completed``.
    """

    def __init__(
        self,
        *,
        config_dir: Path,
        data_dir: Path,
        sync_fn: SyncCallback | None = None,
        notify_fn: NotifyCallback | None = None,
        target_status_fn: StatusReportCallback | None = None,
        browser_service: PersistentBrowserService | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.data_dir = data_dir
        self.target_store = MoodleTargetStore(config_dir)
        self.connection_manager = MoodleConnectionManager(
            config_dir, status_callback=target_status_fn, notify_callback=notify_fn
        )
        self.provider_config_store = ProviderConfigStore(config_dir)
        self.local_store = LocalQuizStore(data_dir)
        self.outbox = OutboxStore(data_dir / "quizzes" / "outbox.db")
        self.sync_fn = sync_fn
        self.notify_fn = notify_fn
        self._browser_service = browser_service
        self._outbox_flush_task: asyncio.Task[None] | None = None
        self._outbox_flush_pending = False

    def _build_provider(self, payload: QuizJobPayload) -> AIProvider:
        cfg = self.provider_config_store.load()
        paths = AgentPaths(self.config_dir, self.data_dir)
        if payload.provider is AIProviderName.OPENAI:
            if cfg.openai_api_key is None:
                raise ValueError(
                    "OpenAI API key not configured (set PONKI_OPENAI_API_KEY or providers.json)"
                )
            return OpenAIProvider(
                api_key=cfg.openai_api_key.get_secret_value(),
                model=payload.model,
                base_url=cfg.openai_base_url,
            )
        if payload.provider is AIProviderName.OLLAMA:
            return OllamaProvider(model=payload.model, base_url=cfg.ollama_base_url)
        if payload.provider is AIProviderName.OPENCODE:
            return OpenCodeProvider(paths, model=payload.model)
        if payload.provider is AIProviderName.CODEX:
            return CodexProvider(paths, model=payload.model)
        raise ValueError(f"unsupported provider: {payload.provider}")

    async def execute(
        self,
        payload: QuizJobPayload,
        *,
        cancel_event: asyncio.Event | None = None,
        transport_override: MoodleTransport | None = None,
        provider_override: AIProvider | None = None,
        target_override: MoodleLabTarget | None = None,
        downloader_transport: Any = None,
        leave_held_open: bool = False,
        leave_open: bool = False,
        min_duration_ms: int | None = None,
    ) -> QuizJobResult:
        run_id = str(payload.quiz_run_id or uuid.uuid4())
        cancel = cancel_event or asyncio.Event()
        init_t0 = time.monotonic()

        target = target_override or self.target_store.require_authorized(payload.target)
        evidence_dir = self.local_store.save_run(
            run_id=run_id,
            target_slug=target.slug,
            quiz_id=payload.quiz_id,
            mode=payload.mode.value,
            engine=payload.engine.value,
            provider=payload.provider.value,
            model=payload.model,
            config=payload.model_dump(mode="json"),
            execution_status=ExecutionStatus.RUNNING,
            evaluation_status=EvaluationStatus.PENDING,
        )

        media_cache = MediaCache(
            evidence_dir / "media",
            attempt_scope=run_id,
            enabled=payload.multimodal.cache_enabled,
        )
        client = MoodleClient(
            target,
            engine=payload.engine,
            browser_service=self._browser_service,
            transport=transport_override,
            attempt_scope=run_id,
            config_dir=self.config_dir,
        )
        provider: AIProvider | None = None
        service: MoodleService | None = None

        try:
            provider = provider_override or self._build_provider(payload)
            transport = await client.connect()
            service = MoodleService(
                target,
                transport,
                payload.quiz_id,
                media_cache=media_cache,
                initial_attempt_id=payload.moodle_attempt_id,
                start_page=payload.start_page,
                multimodal_enabled=payload.multimodal.enabled,
                preserve_original=payload.multimodal.preserve_original,
                download_concurrency=payload.multimodal.download_concurrency,
                screenshot_fallback=payload.multimodal.screenshot_fallback,
                ocr_enabled=payload.multimodal.ocr_enabled,
                ocr_fn=ocr_bytes if payload.multimodal.ocr_enabled else None,
                downloader_transport=downloader_transport,
            )
            await service.initialize()
            if target_override is None:
                fresh_cookies = await transport.session_cookies()
                if fresh_cookies:
                    self.target_store.update_cookies(target.slug, fresh_cookies)
            await self.connection_manager.report_status(
                target.slug,
                MoodleConnectionStatus.CONNECTED,
                detail="Sesión verificada para ejecución de cuestionario",
            )
            init_ms = (time.monotonic() - init_t0) * 1000.0
            timer = QuizTimer(payload.execution)

            self.outbox.enqueue(
                run_id,
                {
                    "attempt_number": 1,
                    "execution_status": ExecutionStatus.RUNNING.value,
                    "evaluation_status": EvaluationStatus.PENDING.value,
                    "progress": {"phase": "running", "current_question": 0},
                    "events": [
                        {
                            "event_uid": make_event_uid(run_id, "started"),
                            "event_type": "run_started",
                            "payload": {
                                "target": target.slug,
                                "quiz_id": payload.quiz_id,
                                "mode": payload.mode.value,
                                "provider": payload.provider.value,
                                "model": payload.model,
                            },
                            "occurred_at": datetime.now(UTC).isoformat(),
                        }
                    ],
                },
            )
            self._schedule_outbox_flush()

            last_progress_notify = time.monotonic()

            async def on_question_done(q: QuizQuestionRecord, res: QuizQuestionResultIn) -> None:
                self.local_store.save_question(run_id, q)
                self.local_store.save_result(run_id, res)
                self.outbox.enqueue(
                    run_id,
                    {
                        "attempt_number": 1,
                        "questions": [q.model_dump(mode="json")],
                        "results": [res.model_dump(mode="json")],
                        "events": [
                            {
                                "event_uid": make_event_uid(run_id, f"q{q.question_index}"),
                                "event_type": "question_completed",
                                "payload": {
                                    "question_id": q.question_id,
                                    "status": res.status.value,
                                    "total_ms": res.total_ms,
                                },
                                "occurred_at": datetime.now(UTC).isoformat(),
                            }
                        ],
                    },
                )
                # Non-blocking coalesced flush keeps FastAPI sync off the quiz hot path.
                self._schedule_outbox_flush()

            async def on_progress(prog: dict[str, Any]) -> None:
                nonlocal last_progress_notify
                now_m = time.monotonic()
                if self.notify_fn and (now_m - last_progress_notify >= 15.0):
                    last_progress_notify = now_m
                    await self.notify_fn(
                        "progress",
                        {
                            "run_id": run_id,
                            "quiz_id": payload.quiz_id,
                            "model": payload.model,
                            **prog,
                        },
                    )

            runner_cls: type[Any]
            if payload.mode is QuizMode.MCP:
                runner_cls = MCPQuizRunner
            elif payload.mode is QuizMode.BROWSER:
                runner_cls = BrowserQuizRunner
            else:
                runner_cls = DirectQuizRunner

            mode_runner = runner_cls(
                run_id=run_id,
                payload=payload,
                service=service,
                provider=provider,
                timer=timer,
                cancel_event=cancel,
                on_question_done=on_question_done,
                on_progress=on_progress,
                leave_held_open=leave_held_open,
                leave_open=leave_open,
                min_duration_ms=min_duration_ms,
            )

            exam_t0 = time.monotonic()
            outcome: ModeRunOutcome = await mode_runner.run()
            exam_total_ms = (time.monotonic() - exam_t0) * 1000.0

            # Single permitted post-close check for grades (NEVER waits if deferred!).
            final_results = list(outcome.results)
            eval_status = EvaluationStatus.PENDING
            raw_score: float | None = None
            max_score: float | None = None

            if not outcome.left_open and outcome.execution_status in (
                ExecutionStatus.COMPLETED,
                ExecutionStatus.PARTIALLY_COMPLETED,
            ):
                try:
                    review = await service.quiz_results()
                except Exception:
                    review = {"available": False}
                final_results, eval_status = reconcile_moodle_review(final_results, review)
                raw_score = review.get("raw_score")
                max_score = review.get("max_score")
                for r in final_results:
                    self.local_store.save_result(run_id, r)

            metrics = compute_metrics(
                final_results,
                base={
                    "init_ms": round(init_ms, 3),
                    "auth_ms": round(service.auth_ms, 3),
                    "exam_total_ms": round(exam_total_ms, 3),
                    "provider": payload.provider.value,
                    "model": payload.model,
                    "mode": payload.mode.value,
                    "engine": payload.engine.value,
                    "agent_version": outcome.agent_version,
                    "connector_version": f"ponki-moodle/{__version__}",
                },
            )
            metrics_dict = metrics.model_dump(mode="json")

            self.local_store.save_run(
                run_id=run_id,
                target_slug=target.slug,
                quiz_id=payload.quiz_id,
                mode=payload.mode.value,
                engine=payload.engine.value,
                provider=payload.provider.value,
                model=payload.model,
                config=payload.model_dump(mode="json"),
                execution_status=outcome.execution_status,
                evaluation_status=eval_status,
                metrics=metrics_dict,
                moodle_attempt_id=outcome.moodle_attempt_id,
                error_message=outcome.error_message,
            )

            self.outbox.enqueue(
                run_id,
                {
                    "attempt_number": 1,
                    "moodle_attempt_id": outcome.moodle_attempt_id,
                    "execution_status": outcome.execution_status.value,
                    "evaluation_status": eval_status.value,
                    "progress": {
                        "current_question": len(final_results),
                        "total_questions": len(final_results),
                        "answered": metrics.answered,
                        "skipped": metrics.skipped,
                        "timeouts": metrics.timeouts,
                        "errors": metrics.errors + metrics.invalid,
                        "phase": outcome.execution_status.value,
                    },
                    "metrics": metrics_dict,
                    "error_message": outcome.error_message,
                    "results": [r.model_dump(mode="json") for r in final_results],
                    "raw_score": raw_score,
                    "max_score": max_score,
                    "events": [
                        {
                            "event_uid": make_event_uid(run_id, "finished"),
                            "event_type": "execution_finished",
                            "payload": {
                                "execution_status": outcome.execution_status.value,
                                "evaluation_status": eval_status.value,
                                "answered": metrics.answered,
                                "total_questions": metrics.total_questions,
                            },
                            "occurred_at": datetime.now(UTC).isoformat(),
                        }
                    ],
                },
            )
            await self._drain_outbox()

            if self.notify_fn is not None:
                await self.notify_fn(
                    "execution_finished",
                    {
                        "run_id": run_id,
                        "target": target.slug,
                        "quiz_id": payload.quiz_id,
                        "mode": payload.mode.value,
                        "provider": payload.provider.value,
                        "model": payload.model,
                        "execution_status": outcome.execution_status.value,
                        "evaluation_status": eval_status.value,
                        "metrics": metrics_dict,
                    },
                )
                if eval_status in (EvaluationStatus.GRADED, EvaluationStatus.PARTIALLY_GRADED):
                    await self.notify_fn(
                        "evaluation_completed",
                        {
                            "run_id": run_id,
                            "target": target.slug,
                            "quiz_id": payload.quiz_id,
                            "provider": payload.provider.value,
                            "model": payload.model,
                            "evaluation_status": eval_status.value,
                            "metrics": metrics_dict,
                        },
                    )

            return QuizJobResult(
                quiz_run_id=payload.quiz_run_id,
                execution_status=outcome.execution_status,
                evaluation_status=eval_status,
                questions_total=metrics.total_questions,
                questions_answered=metrics.answered,
                duration_ms=int((time.monotonic() - init_t0) * 1000.0),
                accuracy=metrics.accuracy,
                total_score=metrics.total_score if metrics.total_score is not None else raw_score,
                max_score=metrics.max_score if metrics.max_score is not None else max_score,
                evidence_dir=str(evidence_dir),
            )
        except Exception as exc:
            if isinstance(exc, MoodleError):
                conn_st = connection_status_for_error(exc)
                ch_url = (
                    exc.challenge_url if isinstance(exc, MoodleManualAuthRequiredError) else None
                )
                await self.connection_manager.report_status(
                    target.slug, conn_st, detail=str(exc)[:500], challenge_url=ch_url
                )
                if isinstance(exc, MoodleQuizPasswordRequiredError) and self.notify_fn is not None:
                    await self.notify_fn(
                        "manual_auth_required",
                        {
                            "target": target.slug,
                            "status": conn_st.value,
                            "detail": str(exc)[:500],
                            "quiz_id": payload.quiz_id,
                        },
                    )
            self.local_store.save_run(
                run_id=run_id,
                target_slug=target.slug,
                quiz_id=payload.quiz_id,
                mode=payload.mode.value,
                engine=payload.engine.value,
                provider=payload.provider.value,
                model=payload.model,
                config=payload.model_dump(mode="json"),
                execution_status=ExecutionStatus.FAILED,
                evaluation_status=EvaluationStatus.PENDING,
                error_message=str(exc)[:1000],
            )
            self.outbox.enqueue(
                run_id,
                {
                    "attempt_number": 1,
                    "execution_status": ExecutionStatus.FAILED.value,
                    "error_message": str(exc)[:1000],
                },
            )
            await self._drain_outbox()
            raise
        finally:
            if provider is not None:
                await provider.close()
            if service is not None:
                await service.close()
            else:
                await client.close()

    async def sync_deferred_grades(
        self,
        payload: QuizSyncGradesPayload,
        *,
        transport_override: MoodleTransport | None = None,
        target_override: MoodleLabTarget | None = None,
        engine_override: Any = None,
    ) -> QuizJobResult:
        """Independent deferred grade fetch — never re-runs the exam or spends AI tokens."""
        t0 = time.monotonic()
        run_id = str(payload.quiz_run_id)
        local_run = self.local_store.load_run(run_id)
        results = self.local_store.load_results(run_id)
        target = target_override or self.target_store.require_authorized(payload.target)

        attempt_id = payload.moodle_attempt_id or (
            local_run.get("moodle_attempt_id") if local_run else None
        )
        engine_str = (local_run or {}).get("engine") or "rest"
        from ponki_contracts.quizzes import QuizEngine

        resolved_engine = engine_override or QuizEngine(engine_str)
        client = MoodleClient(
            target,
            engine=resolved_engine,
            browser_service=self._browser_service,
            transport=transport_override,
            attempt_scope=f"sync-{run_id[:12]}",
            config_dir=self.config_dir,
        )
        service: MoodleService | None = None
        try:
            transport = await client.connect()
            ev_dir = self.local_store.evidence_dir(run_id)
            service = MoodleService(
                target,
                transport,
                payload.quiz_id,
                media_cache=MediaCache(ev_dir / "media", attempt_scope=run_id),
                multimodal_enabled=False,
            )
            await service.initialize()
            if target_override is None:
                fresh_cookies = await transport.session_cookies()
                if fresh_cookies:
                    self.target_store.update_cookies(target.slug, fresh_cookies)
            await self.connection_manager.report_status(
                target.slug,
                MoodleConnectionStatus.CONNECTED,
                detail="Sesión verificada para ejecución de cuestionario",
            )
            review = await service.fetch_deferred_grades(attempt_id)
        finally:
            if service is not None:
                await service.close()
            else:
                await client.close()

        reconciled, eval_status = reconcile_moodle_review(results, review)
        for r in reconciled:
            self.local_store.save_result(run_id, r)

        prev_exec = ExecutionStatus((local_run or {}).get("execution_status") or "completed")
        base_metrics = (local_run or {}).get("metrics") or {}
        metrics = compute_metrics(reconciled, base=base_metrics)
        metrics_dict = metrics.model_dump(mode="json")

        if local_run is not None:
            self.local_store.save_run(
                run_id=run_id,
                target_slug=target.slug,
                quiz_id=payload.quiz_id,
                mode=local_run["mode"],
                engine=local_run["engine"],
                provider=local_run["provider"],
                model=local_run["model"],
                config=local_run["config"],
                execution_status=prev_exec,
                evaluation_status=eval_status,
                metrics=metrics_dict,
                moodle_attempt_id=attempt_id,
            )

        self.outbox.enqueue(
            run_id,
            {
                "attempt_number": 1,
                "moodle_attempt_id": attempt_id,
                "evaluation_status": eval_status.value,
                "metrics": metrics_dict,
                "results": [r.model_dump(mode="json") for r in reconciled],
                "raw_score": review.get("raw_score"),
                "max_score": review.get("max_score"),
                "events": [
                    {
                        "event_uid": make_event_uid(run_id, "grades-sync"),
                        "event_type": "evaluation_synced",
                        "payload": {
                            "evaluation_status": eval_status.value,
                            "available": bool(review.get("available")),
                            "graded_questions": metrics.graded_questions,
                        },
                        "occurred_at": datetime.now(UTC).isoformat(),
                    }
                ],
            },
        )
        await self._flush_outbox()

        if self.notify_fn is not None and eval_status in (
            EvaluationStatus.GRADED,
            EvaluationStatus.PARTIALLY_GRADED,
        ):
            await self.notify_fn(
                "evaluation_completed",
                {
                    "run_id": run_id,
                    "target": target.slug,
                    "quiz_id": payload.quiz_id,
                    "provider": (local_run or {}).get("provider", ""),
                    "model": (local_run or {}).get("model", ""),
                    "evaluation_status": eval_status.value,
                    "metrics": metrics_dict,
                },
            )

        return QuizJobResult(
            quiz_run_id=payload.quiz_run_id,
            execution_status=prev_exec,
            evaluation_status=eval_status,
            questions_total=metrics.total_questions,
            questions_answered=metrics.answered,
            duration_ms=int((time.monotonic() - t0) * 1000.0),
            accuracy=metrics.accuracy,
            total_score=metrics.total_score
            if metrics.total_score is not None
            else review.get("raw_score"),
            max_score=metrics.max_score
            if metrics.max_score is not None
            else review.get("max_score"),
            evidence_dir=str(self.local_store.evidence_dir(run_id)),
        )

    def _schedule_outbox_flush(self) -> None:
        """Trigger a single coalesced background outbox flush without blocking the exam loop."""
        if self.sync_fn is None:
            return
        self._outbox_flush_pending = True
        if self._outbox_flush_task is None or self._outbox_flush_task.done():
            self._outbox_flush_task = asyncio.create_task(self._flush_outbox_loop())

    async def _flush_outbox_loop(self) -> None:
        while self._outbox_flush_pending:
            self._outbox_flush_pending = False
            await self._flush_outbox()

    async def _drain_outbox(self) -> None:
        """Await any in-flight background outbox flush and send remaining queued items."""
        task = self._outbox_flush_task
        if task is not None and not task.done():
            await task
        self._outbox_flush_task = None
        self._outbox_flush_pending = False
        await self._flush_outbox()

    async def _flush_outbox(self) -> None:
        if self.sync_fn is None:
            return
        try:
            await self.outbox.flush(self.sync_fn)
        except Exception as exc:
            # Outbox preserves entries durably for retry on reconnect.
            logging.getLogger(__name__).debug("Quiz outbox flush deferred: %s", exc)
