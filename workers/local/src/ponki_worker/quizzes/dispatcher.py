"""Dispatcher integration registering ``quiz.moodle`` & ``quiz.moodle.sync_grades``."""

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from ponki_contracts.jobs import JobType
from ponki_contracts.quizzes import (
    QuizJobPayload,
    QuizJobResult,
    QuizSyncGradesPayload,
)
from ponki_worker.errors import PonkiError
from ponki_worker.handlers import HandlerFailedError, JobContext, LocalHandler
from ponki_worker.integrations.moodle.connections import StatusReportCallback
from ponki_worker.integrations.moodle.errors import MoodleError
from ponki_worker.quizzes.runner import NotifyCallback, QuizRunner
from ponki_worker.storage.outbox import SyncCallback


def build_quiz_handlers(
    *,
    config_dir: Path,
    data_dir: Path,
    sync_fn: SyncCallback | None = None,
    notify_fn: NotifyCallback | None = None,
    target_status_fn: StatusReportCallback | None = None,
) -> list[LocalHandler]:
    """Build local worker handlers for Moodle AI quizzes and deferred grade sync."""
    runner = QuizRunner(
        config_dir=config_dir,
        data_dir=data_dir,
        sync_fn=sync_fn,
        notify_fn=notify_fn,
        target_status_fn=target_status_fn,
    )

    async def run_quiz(payload: QuizJobPayload, ctx: JobContext) -> QuizJobResult:
        try:
            return await runner.execute(payload, cancel_event=ctx.cancel_event)
        except (MoodleError, PonkiError, ValueError) as exc:
            code = exc.code if isinstance(exc, MoodleError) else "quiz_error"
            raise HandlerFailedError(code.lower(), str(exc)[:1000], retryable=False) from None

    async def sync_grades(payload: QuizSyncGradesPayload, ctx: JobContext) -> QuizJobResult:
        await ctx.checkpoint()
        try:
            return await runner.sync_deferred_grades(payload)
        except (MoodleError, PonkiError, ValueError) as exc:
            code = exc.code if isinstance(exc, MoodleError) else "grade_sync_error"
            raise HandlerFailedError(code.lower(), str(exc)[:1000], retryable=True) from None

    def timeout_for_quiz(payload: QuizJobPayload) -> float:
        return max(60.0, payload.execution.exam_timeout_ms / 1000.0 + 120.0)

    return [
        LocalHandler(
            JobType.QUIZ_MOODLE,
            run_quiz,
            timeout_for=timeout_for_quiz,
        ),
        LocalHandler(
            JobType.QUIZ_SYNC_GRADES,
            sync_grades,
            timeout_seconds=120.0,
        ),
    ]


def make_api_sync_callback(
    sync_call: Callable[[UUID, dict[str, Any]], Awaitable[Any]],
) -> SyncCallback:
    async def _cb(run_id: str, payload: dict[str, Any]) -> None:
        await sync_call(UUID(run_id), payload)

    return _cb
