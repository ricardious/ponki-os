"""Typed quiz engine errors."""

from ponki_worker.errors import PonkiError


class QuizError(PonkiError):
    """Base error for quiz engine failures."""


class QuizTimeoutError(QuizError):
    """Raised when an exam or question deadline expires."""


class QuizCancelledError(QuizError):
    """Raised when a quiz run is cancelled cooperatively."""


class QuizConfigError(QuizError):
    """Raised when quiz configuration or target/provider setup is invalid."""
