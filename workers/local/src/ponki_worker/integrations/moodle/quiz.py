"""Moodle quiz session controller adapted from MoodleSolver ``quizapi.py`` & ``watcher.py``."""

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from ponki_contracts.benchmarks import BenchmarkQuestionRecord, QuestionType
from ponki_worker.integrations.moodle.errors import (
    MoodleError,
    MoodleStateMismatchError,
)
from ponki_worker.integrations.moodle.transports.base import (
    MoodleTransport,
    QuizInfo,
    QuizPageState,
)


def question_state_hash(question: BenchmarkQuestionRecord) -> str:
    """SHA-256 fingerprint of the active question state (replaces upstream MD5)."""
    blob = json.dumps(
        {
            "id": question.question_id,
            "key": question.question_key,
            "type": question.question_type.value,
            "options": [o.option_key for o in question.options],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass(slots=True)
class AttemptTracker:
    quiz_id: str
    attempt_id: str | None = None
    started: bool = False
    finished: bool = False
    current_page: int = 0
    cursor_in_page: int = 0
    page_state: QuizPageState | None = None
    seen_question_ids: set[str] = field(default_factory=set)
    answered_question_ids: set[str] = field(default_factory=set)
    skipped_question_ids: set[str] = field(default_factory=set)
    reconnects: int = 0


class QuizController:
    """Manages quiz attempt navigation (single & multi-question pages), recovery and finish.

    Enforces strict separation: never attempts to fetch review/grades while ``finished`` is False.
    """

    def __init__(
        self,
        transport: MoodleTransport,
        quiz_id: str,
        *,
        initial_attempt_id: str | None = None,
        start_page: int | None = None,
    ) -> None:
        self.transport = transport
        self.tracker = AttemptTracker(quiz_id=quiz_id, attempt_id=initial_attempt_id)
        self._initial_attempt_id = initial_attempt_id
        self._start_page = start_page

    async def info(self) -> QuizInfo:
        return await self.transport.get_quiz_info(self.tracker.quiz_id)

    async def start(self) -> str:
        if self.tracker.started and self.tracker.attempt_id:
            return self.tracker.attempt_id
        attempt_id = await self.transport.start_or_resume_attempt(
            self.tracker.quiz_id,
            attempt_id=self._initial_attempt_id,
            start_page=self._start_page,
        )
        self.tracker.attempt_id = attempt_id
        self.tracker.started = True
        self.tracker.finished = False
        await self.refresh_page()
        return attempt_id

    async def refresh_page(self) -> QuizPageState:
        state = await self.transport.read_page()
        if state.attempt_id and not self.tracker.attempt_id:
            self.tracker.attempt_id = state.attempt_id
        self.tracker.page_state = state
        self.tracker.current_page = state.page
        if state.is_finished:
            self.tracker.finished = True
        return state

    async def recover_session(self) -> QuizPageState:
        """Reconnect and resume the current attempt after a transient interruption."""
        self.tracker.reconnects += 1
        await self.transport.authenticate()
        await self.transport.start_or_resume_attempt(
            self.tracker.quiz_id,
            attempt_id=self.tracker.attempt_id or self._initial_attempt_id,
            start_page=self.tracker.current_page,
        )
        return await self.refresh_page()

    async def current_question(self) -> BenchmarkQuestionRecord | None:
        if self.tracker.finished:
            return None
        if self.tracker.page_state is None:
            await self.refresh_page()
        state = self.tracker.page_state
        if state is None or state.is_summary or state.is_finished:
            return None
        while self.tracker.cursor_in_page < len(state.questions):
            q = state.questions[self.tracker.cursor_in_page]
            self.tracker.seen_question_ids.add(q.question_id)
            return q
        return None

    async def submit_answer(
        self,
        question: BenchmarkQuestionRecord,
        *,
        selected: list[int],
        text: str | None,
        fields: dict[str, str],
    ) -> dict[str, Any]:
        if self.tracker.finished:
            raise MoodleStateMismatchError("attempt is already finished")
        live = await self.current_question()
        if live is None or live.question_id != question.question_id:
            found_id = live.question_id if live else "none"
            raise MoodleStateMismatchError(
                f"expected active question {question.question_id}, found {found_id}"
            )
        if question.question_type is QuestionType.UNSUPPORTED:
            raise MoodleError(
                "E_UNSUPPORTED_QUESTION", f"question {question.question_id} is unsupported"
            )

        outcome = await self.transport.apply_answer(
            question, selected=selected, text=text, fields=fields
        )
        if not outcome.get("ok"):
            reason = outcome.get("reason", "unknown")
            raise MoodleError(
                "E_NO_MATCH",
                f"failed to apply answer for {question.question_id}: {reason}",
            )
        self.tracker.answered_question_ids.add(question.question_id)
        return outcome

    async def advance(self) -> BenchmarkQuestionRecord | None:
        """Move to the next question on the current page, or turn the page in Moodle."""
        if self.tracker.finished:
            return None
        state = self.tracker.page_state
        if state is None:
            state = await self.refresh_page()
        if self.tracker.cursor_in_page + 1 < len(state.questions):
            self.tracker.cursor_in_page += 1
            return await self.current_question()
        if state.is_summary or not state.has_next:
            return None
        next_state = await self.transport.next_page()
        self.tracker.page_state = next_state
        self.tracker.current_page = next_state.page
        self.tracker.cursor_in_page = 0
        if next_state.is_finished:
            self.tracker.finished = True
            return None
        return await self.current_question()

    async def skip_current(self) -> BenchmarkQuestionRecord | None:
        cur = await self.current_question()
        if cur is not None:
            self.tracker.skipped_question_ids.add(cur.question_id)
        return await self.advance()

    async def finish(self) -> dict[str, Any]:
        if self.tracker.finished:
            return {
                "finished": True,
                "already_finished": True,
                "attempt_id": self.tracker.attempt_id,
            }
        res = await self.transport.finish_attempt()
        self.tracker.finished = True
        return {**res, "attempt_id": self.tracker.attempt_id}

    async def results_after_finish(self) -> dict[str, Any]:
        """Fetch permitted Moodle results ONLY after the attempt has been finished."""
        if not self.tracker.finished:
            raise MoodleError("E_EARLY_RESULTS_FORBIDDEN")
        return await self.transport.fetch_review_grades(
            self.tracker.quiz_id, self.tracker.attempt_id
        )

    async def remaining_ms(self) -> int | None:
        if self.tracker.page_state is None and self.tracker.started and not self.tracker.finished:
            await self.refresh_page()
        return self.tracker.page_state.remaining_ms if self.tracker.page_state else None
