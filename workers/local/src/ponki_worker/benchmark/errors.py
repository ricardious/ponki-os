"""Typed benchmark engine errors."""

from ponki_worker.errors import PonkiError


class BenchmarkError(PonkiError):
    """Base error for benchmark engine failures."""


class BenchmarkTimeoutError(BenchmarkError):
    """Raised when an exam or question deadline expires."""


class BenchmarkCancelledError(BenchmarkError):
    """Raised when a benchmark run is cancelled cooperatively."""


class BenchmarkConfigError(BenchmarkError):
    """Raised when benchmark configuration or target/provider setup is invalid."""
