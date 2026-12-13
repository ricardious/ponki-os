"""Which handlers this PC can really run. An agent that is not ready is not offered."""

from collections.abc import Iterable
from typing import Any

from ponki_contracts.jobs import Capability
from ponki_worker.agents.antigravity import AntigravityAdapter
from ponki_worker.agents.base import AgentAdapter, AgentPaths, AgentRunner
from ponki_worker.agents.codex import CodexAdapter
from ponki_worker.agents.opencode import OpenCodeAdapter
from ponki_worker.handlers import ECHO, HandlerRegistry, LocalHandler
from ponki_worker.isolation import check_isolation
from ponki_worker.storage.outbox import SyncCallback


def adapters(paths: AgentPaths) -> list[AntigravityAdapter | CodexAdapter | OpenCodeAdapter]:
    return [AntigravityAdapter(paths), CodexAdapter(paths), OpenCodeAdapter(paths)]


async def agent_problems(paths: AgentPaths) -> dict[str, str | None]:
    """Per agent, why it cannot run (``None`` = ready). Isolation is tested for real."""
    found = {a.name: a.problem() for a in adapters(paths)}
    if None in found.values() and (reason := await check_isolation()):
        return {name: problem or f"isolation: {reason}" for name, problem in found.items()}
    return found


async def build_registry(
    paths: AgentPaths,
    *,
    wanted: Iterable[Capability] | None = None,
    include_quizzes: bool = False,
    quiz_sync_fn: SyncCallback | None = None,
    quiz_notify_fn: Any = None,
    quiz_target_status_fn: Any = None,
) -> HandlerRegistry:
    """Echo plus ready agents and optional Moodle quiz handlers."""
    allowed = None if wanted is None else set(wanted)
    handlers = [ECHO]
    if include_quizzes or (allowed is not None and Capability.QUIZ_MOODLE in allowed):
        from ponki_worker.quizzes.dispatcher import build_quiz_handlers

        handlers.extend(
            build_quiz_handlers(
                config_dir=paths.config_dir,
                data_dir=paths.data_dir,
                sync_fn=quiz_sync_fn,
                notify_fn=quiz_notify_fn,
                target_status_fn=quiz_target_status_fn,
            )
        )
    candidates: list[AgentAdapter] = [
        a for a in adapters(paths) if allowed is None or a.capability in allowed
    ]
    if not candidates:
        return HandlerRegistry(handlers)
    problems = await agent_problems(paths)
    for adapter in candidates:
        if problems[adapter.name] is None:
            runner = AgentRunner(adapter, paths)
            handlers.append(
                LocalHandler(adapter.job_type, runner, timeout_for=AgentRunner.timeout_for)
            )
    return HandlerRegistry(handlers)
