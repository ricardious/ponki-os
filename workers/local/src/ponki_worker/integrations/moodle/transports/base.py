"""Transport protocols decoupling Moodle Core from specific browser/HTTP drivers."""

from dataclasses import dataclass, field
from typing import Any, Protocol

from ponki_contracts.benchmarks import BenchmarkQuestionRecord


@dataclass(slots=True)
class QuizInfo:
    quiz_id: str
    title: str = ""
    available: bool = True
    can_start: bool = True
    can_continue: bool = False
    attempts_left: int | None = None
    attempt_id: str | None = None
    time_limit_ms: int | None = None


@dataclass(slots=True)
class QuizPageState:
    url: str
    attempt_id: str | None
    page: int
    questions: list[BenchmarkQuestionRecord] = field(default_factory=list)
    remaining_ms: int | None = None
    is_summary: bool = False
    is_finished: bool = False
    has_next: bool = False
    has_prev: bool = False
    is_sequential: bool = False
    raw_navigation: dict[str, Any] = field(default_factory=dict)


class BrowserSession(Protocol):
    """Contract for persistent, attempt-isolated browser sessions (ADR-0027)."""

    async def evaluate(self, script: str) -> Any: ...

    async def navigate(self, url: str) -> None: ...

    async def current_url(self) -> str: ...

    async def screenshot(self, selector: str | None = None) -> bytes | None: ...

    async def cookies(self) -> dict[str, str]: ...

    async def close(self) -> None: ...


class MoodleTransport(Protocol):
    """Transport-agnostic Moodle quiz operations shared by Browser and REST backends."""

    async def authenticate(self) -> dict[str, Any]: ...

    async def get_quiz_info(self, quiz_id: str) -> QuizInfo: ...

    async def start_or_resume_attempt(
        self,
        quiz_id: str,
        *,
        attempt_id: str | None = None,
        start_page: int | None = None,
    ) -> str: ...

    async def read_page(self) -> QuizPageState: ...

    async def apply_answer(
        self,
        question: BenchmarkQuestionRecord,
        *,
        selected: list[int],
        text: str | None,
        fields: dict[str, str],
    ) -> dict[str, Any]: ...

    async def next_page(self) -> QuizPageState: ...

    async def finish_attempt(self) -> dict[str, Any]: ...

    async def fetch_review_grades(self, quiz_id: str, attempt_id: str | None) -> dict[str, Any]: ...

    async def screenshot(self, selector: str | None = None) -> bytes | None: ...

    async def session_cookies(self) -> dict[str, str]: ...

    async def close(self) -> None: ...
