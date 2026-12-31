"""Browser Quiz Runner: captures browser UI/screenshot context & drives Moodle UI."""

import asyncio
from collections.abc import Awaitable, Callable

from ponki_contracts.quizzes import (
    QuizJobPayload,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.providers.base import AIProvider
from ponki_worker.quizzes.direct_runner import (
    DirectQuizRunner,
    ModeRunOutcome,
    ProgressCallback,
)
from ponki_worker.quizzes.timer import QuizTimer


class BrowserQuizRunner:
    """Executes the ``browser`` quiz modality separately from ``direct`` and ``mcp``.

    Uses the persistent browser session + DOM interaction layer (with screenshot capture
    when available) and delegates core timing/validation/submission to the shared
    MoodleService without duplicating extraction or timer logic.
    """

    def __init__(
        self,
        *,
        run_id: str,
        payload: QuizJobPayload,
        service: MoodleService,
        provider: AIProvider,
        timer: QuizTimer,
        cancel_event: asyncio.Event,
        on_question_done: Callable[[QuizQuestionRecord, QuizQuestionResultIn], Awaitable[None]]
        | None = None,
        on_progress: ProgressCallback | None = None,
        leave_held_open: bool = False,
        leave_open: bool = False,
        min_duration_ms: int | None = None,
    ) -> None:
        self._delegate = DirectQuizRunner(
            run_id=run_id,
            payload=payload,
            service=service,
            provider=provider,
            timer=timer,
            cancel_event=cancel_event,
            on_question_done=on_question_done,
            on_progress=on_progress,
            leave_held_open=leave_held_open,
            leave_open=leave_open,
            min_duration_ms=min_duration_ms,
        )

    async def run(self) -> ModeRunOutcome:
        return await self._delegate.run()
