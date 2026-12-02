"""Explicit allowlist of job handlers.

Only job types registered here are ever executed. Payloads are validated against the
shared contract model *before* a handler runs and results are validated *after*; payload
content is treated as untrusted data, never as instructions. There is no generic "run a
command" handler and there never will be one driven by API input.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from ponki_contracts.common import RequestModel
from ponki_contracts.jobs import JOB_HANDLERS, Capability, EchoPayload, EchoResult, JobType


class JobCancelledError(Exception):
    """Raised by :meth:`JobContext.checkpoint` when the job must stop cooperatively."""


class HandlerFailedError(Exception):
    """Expected failure with a code and a message that are safe to send to the API."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(slots=True)
class JobContext:
    """Passed to handlers so they can stop cooperatively (cancel, lease loss, timeout)."""

    job_id: UUID
    attempt: int
    cancel_event: asyncio.Event

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    async def checkpoint(self) -> None:
        """Yield to the loop and raise :class:`JobCancelledError` if asked to stop."""
        await asyncio.sleep(0)
        if self.cancel_event.is_set():
            raise JobCancelledError


HandlerFunc = Callable[[Any, JobContext], Awaitable[RequestModel]]


@dataclass(frozen=True, slots=True)
class LocalHandler:
    job_type: JobType
    run: HandlerFunc
    timeout_seconds: float | None = None
    # Limit taken from the validated payload; replaces the worker's default job timeout.
    timeout_for: Callable[[Any], float] | None = None


async def echo_handler(payload: EchoPayload, ctx: JobContext) -> EchoResult:
    """Return the validated message unchanged. Pure; no I/O, no interpretation."""
    await ctx.checkpoint()
    return EchoResult(message=payload.message)


ECHO = LocalHandler(JobType.ECHO, echo_handler, timeout_seconds=30.0)


class HandlerRegistry:
    def __init__(self, handlers: Iterable[LocalHandler]) -> None:
        self._handlers: dict[JobType, LocalHandler] = {}
        for handler in handlers:
            if handler.job_type not in JOB_HANDLERS:
                raise ValueError(f"no shared contract for job type {handler.job_type!r}")
            if handler.job_type in self._handlers:
                raise ValueError(f"duplicate handler for {handler.job_type.value}")
            self._handlers[handler.job_type] = handler

    def get(self, job_type: str) -> LocalHandler | None:
        try:
            return self._handlers.get(JobType(job_type))
        except ValueError:
            return None

    def job_types(self) -> list[JobType]:
        return sorted(self._handlers, key=lambda t: t.value)

    def capabilities(self) -> list[Capability]:
        caps: set[Capability] = set()
        for job_type in self._handlers:
            caps |= JOB_HANDLERS[job_type].required_capabilities
        return sorted(caps, key=lambda c: c.value)

    def runnable_types(self, granted: Iterable[Capability]) -> list[JobType]:
        """Job types this worker can run *and* is allowed to run with ``granted``."""
        granted_set = set(granted)
        return [t for t in self.job_types() if JOB_HANDLERS[t].required_capabilities <= granted_set]

    def as_mapping(self) -> Mapping[JobType, LocalHandler]:
        return dict(self._handlers)


def default_registry() -> HandlerRegistry:
    """Echo only. Agents are added by ``ponki_worker.agents.build_registry``."""
    return HandlerRegistry([ECHO])
