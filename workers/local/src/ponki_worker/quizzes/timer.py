"""Monotonic deadlines, 4-phase timing, and 5 response modes (ADR-0027).

Never uses wall-clock system time to measure durations or enforce deadlines.
Respects the minimum of: exam deadline, Moodle remaining timer, and per-question
deadline, reserving ``submission_reserve_ms`` for answer submission and finish.
"""

import asyncio
import time
from contextlib import suppress
from dataclasses import dataclass

from ponki_contracts.quizzes import QuizExecutionConfig, ResponseMode


class Deadline:
    """Monotonic deadline tracker enforcing strict upper time bounds."""

    def __init__(self, timeout_ms: int) -> None:
        if timeout_ms <= 0:
            raise ValueError("Invalid timeout")
        self.timeout_ms = timeout_ms
        self.started_at = time.monotonic()
        self.ends_at = self.started_at + timeout_ms / 1000.0

    def elapsed_ms(self) -> float:
        return max(0.0, (time.monotonic() - self.started_at) * 1000.0)

    def remaining_seconds(self) -> float:
        return max(0.0, self.ends_at - time.monotonic())

    def remaining_ms(self) -> int:
        return int(self.remaining_seconds() * 1000.0)

    def expired(self) -> bool:
        return self.remaining_seconds() <= 0.0

    def ensure(self) -> None:
        if self.expired():
            raise TimeoutError("Deadline exceeded")


@dataclass(slots=True)
class QuestionTiming:
    """Four independent monotonic measurements for one question lifecycle."""

    extraction_ms: float = 0.0
    download_ms: float = 0.0
    processing_ms: float = 0.0
    serialization_ms: float = 0.0
    inference_ms: float = 0.0
    submission_ms: float = 0.0
    total_ms: float = 0.0


class QuizTimer:
    """Computes effective question budgets and applies response-mode pacing."""

    def __init__(self, config: QuizExecutionConfig) -> None:
        self.config = config
        self.exam_deadline = Deadline(config.exam_timeout_ms)

    def effective_budget_ms(
        self,
        *,
        moodle_remaining_ms: int | None = None,
        questions_remaining_hint: int | None = None,
    ) -> int:
        """Compute available inference/question budget honoring Moodle + exam + question limits."""
        candidates = [self.exam_deadline.remaining_ms()]
        if moodle_remaining_ms is not None and moodle_remaining_ms > 0:
            candidates.append(moodle_remaining_ms)

        global_available = min(candidates) - self.config.submission_reserve_ms
        if global_available <= 0:
            return 0

        mode = self.config.response_mode
        if mode is ResponseMode.UNLIMITED_PER_QUESTION:
            return global_available
        if (
            mode is ResponseMode.ADAPTIVE
            and questions_remaining_hint
            and questions_remaining_hint > 0
        ):
            share = max(500, global_available // questions_remaining_hint)
            return min(global_available, share, self.config.question_timeout_ms)
        return min(global_available, self.config.question_timeout_ms)

    def question_deadline(
        self,
        *,
        moodle_remaining_ms: int | None = None,
        questions_remaining_hint: int | None = None,
    ) -> Deadline:
        budget = self.effective_budget_ms(
            moodle_remaining_ms=moodle_remaining_ms,
            questions_remaining_hint=questions_remaining_hint,
        )
        if budget <= 0:
            raise TimeoutError(
                "Exam deadline reached (no budget remaining after submission reserve)"
            )
        return Deadline(budget)

    async def apply_response_pacing(
        self,
        *,
        question_deadline: Deadline,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Apply optional fixed_delay pacing before submission without exceeding deadlines."""
        if self.config.response_mode is not ResponseMode.FIXED_DELAY:
            return
        delay_ms = self.config.fixed_delay_ms
        if delay_ms <= 0:
            return
        wait_s = min(delay_ms / 1000.0, max(0.0, question_deadline.remaining_seconds()))
        if wait_s <= 0:
            return
        if cancel_event is None:
            await asyncio.sleep(wait_s)
            return
        with suppress(TimeoutError):
            await asyncio.wait_for(cancel_event.wait(), timeout=wait_s)

    async def wait_for_min_duration(
        self,
        min_duration_ms: int | None,
        *,
        moodle_remaining_ms: int | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> bool:
        """Wait before final submission until ``min_duration_ms`` has elapsed.

        Never exceeds Moodle's remaining timer (keeping a 15 s safety margin) or
        ``exam_deadline`` minus ``submission_reserve_ms``. Returns ``True`` if
        cancelled while waiting, ``False`` otherwise.
        """
        if not min_duration_ms or min_duration_ms <= 0:
            return False
        wait_ms = float(min_duration_ms) - self.exam_deadline.elapsed_ms()
        if wait_ms <= 0:
            return False
        caps: list[float] = [
            float(self.exam_deadline.remaining_ms() - self.config.submission_reserve_ms)
        ]
        if moodle_remaining_ms is not None and moodle_remaining_ms > 0:
            safety_ms = max(15_000, self.config.submission_reserve_ms)
            caps.append(float(moodle_remaining_ms - safety_ms))
        wait_ms = min(wait_ms, *caps)
        if wait_ms <= 0:
            return False
        wait_s = wait_ms / 1000.0
        if cancel_event is None:
            await asyncio.sleep(wait_s)
            return False
        try:
            await asyncio.wait_for(cancel_event.wait(), timeout=wait_s)
            return True
        except TimeoutError:
            return False
