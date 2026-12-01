"""Exponential backoff with jitter and adaptive polling.

Both are pure, synchronous state machines with an injectable RNG so they can be tested
deterministically; the async loops only ``sleep`` for the delays they return.
"""

import random
from collections.abc import Callable

Uniform = Callable[[float, float], float]


class ExponentialBackoff:
    """Equal-jitter backoff: ``d/2 + U(0, d/2)`` with ``d = min(max, base * 2**n)``.

    Keeps a guaranteed minimum wait (unlike full jitter) while still de-synchronising
    workers that lost the connection at the same time.
    """

    def __init__(self, base: float, maximum: float, *, uniform: Uniform | None = None) -> None:
        if not 0 < base <= maximum:
            raise ValueError("backoff must satisfy 0 < base <= maximum")
        self.base = base
        self.maximum = maximum
        self.failures = 0
        self._uniform = uniform or random.uniform

    def next_delay(self, *, at_least: float | None = None) -> float:
        ceiling = min(self.maximum, self.base * 2 ** min(self.failures, 30))
        self.failures += 1
        delay = ceiling / 2 + self._uniform(0.0, ceiling / 2)
        return max(delay, at_least or 0.0)

    def reset(self) -> None:
        self.failures = 0


class AdaptivePoller:
    """Decides how long to wait before the next claim.

    * A claim returned a job → poll again immediately (the queue may hold more work).
    * Empty queue → wait grows exponentially from ``minimum`` to ``maximum``.
    * The server's hints (``retry_after_seconds``, ``poll_interval_seconds``) are floors:
      the worker never polls faster than the server asks, even if that exceeds ``maximum``.
    * Jitter only ever lengthens the delay, so it never violates the server's floor.
    """

    def __init__(
        self,
        minimum: float,
        maximum: float,
        *,
        jitter: float = 0.1,
        uniform: Uniform | None = None,
    ) -> None:
        if not 0 < minimum <= maximum:
            raise ValueError("poller must satisfy 0 < minimum <= maximum")
        self.minimum = minimum
        self.maximum = maximum
        self.jitter = jitter
        self.empty_streak = 0
        self.server_poll_interval: float = 0.0
        self._uniform = uniform or random.uniform

    def set_server_poll_interval(self, seconds: float) -> None:
        self.server_poll_interval = max(seconds, 0.0)

    def on_job(self) -> float:
        self.empty_streak = 0
        return 0.0

    def on_empty(self, retry_after: float = 0.0) -> float:
        delay = min(self.maximum, self.minimum * 2 ** min(self.empty_streak, 30))
        self.empty_streak += 1
        delay = max(delay, retry_after, self.server_poll_interval)
        return delay * (1 + self._uniform(0.0, self.jitter))
