"""Browser Benchmark Runner: captures browser UI/screenshot context & drives Moodle UI."""

import asyncio
from collections.abc import Awaitable, Callable

from ponki_contracts.benchmarks import (
    BenchmarkJobPayload,
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultIn,
)
from ponki_worker.benchmark.direct_runner import (
    DirectBenchmarkRunner,
    ModeRunOutcome,
    ProgressCallback,
)
from ponki_worker.benchmark.timer import BenchmarkTimer
from ponki_worker.integrations.moodle.service import MoodleService
from ponki_worker.providers.base import AIProvider


class BrowserBenchmarkRunner:
    """Executes the ``browser`` benchmark modality separately from ``direct`` and ``mcp``.

    Uses the persistent browser session + DOM interaction layer (with screenshot capture
    when available) and delegates core timing/validation/submission to the shared
    MoodleService without duplicating extraction or timer logic.
    """

    def __init__(
        self,
        *,
        run_id: str,
        payload: BenchmarkJobPayload,
        service: MoodleService,
        provider: AIProvider,
        timer: BenchmarkTimer,
        cancel_event: asyncio.Event,
        on_question_done: Callable[
            [BenchmarkQuestionRecord, BenchmarkQuestionResultIn], Awaitable[None]
        ]
        | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self._delegate = DirectBenchmarkRunner(
            run_id=run_id,
            payload=payload,
            service=service,
            provider=provider,
            timer=timer,
            cancel_event=cancel_event,
            on_question_done=on_question_done,
            on_progress=on_progress,
        )

    async def run(self) -> ModeRunOutcome:
        return await self._delegate.run()
