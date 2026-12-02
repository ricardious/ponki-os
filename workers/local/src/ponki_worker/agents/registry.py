"""Which handlers this PC can really run. An agent that is not ready is not offered."""

from collections.abc import Iterable

from ponki_contracts.jobs import Capability
from ponki_worker.agents.base import AgentAdapter, AgentPaths, AgentRunner
from ponki_worker.agents.codex import CodexAdapter
from ponki_worker.agents.opencode import OpenCodeAdapter
from ponki_worker.handlers import ECHO, HandlerRegistry, LocalHandler
from ponki_worker.isolation import check_isolation


def adapters(paths: AgentPaths) -> list[CodexAdapter | OpenCodeAdapter]:
    return [CodexAdapter(paths), OpenCodeAdapter(paths)]


async def agent_problems(paths: AgentPaths) -> dict[str, str | None]:
    """Per agent, why it cannot run (``None`` = ready). Isolation is tested for real."""
    found = {a.name: a.problem() for a in adapters(paths)}
    if None in found.values() and (reason := await check_isolation()):
        return {name: problem or f"isolation: {reason}" for name, problem in found.items()}
    return found


async def build_registry(
    paths: AgentPaths, *, wanted: Iterable[Capability] | None = None
) -> HandlerRegistry:
    """Echo plus the ready agents. ``wanted`` skips the checks for capabilities not granted."""
    allowed = None if wanted is None else set(wanted)
    candidates: list[AgentAdapter] = [
        a for a in adapters(paths) if allowed is None or a.capability in allowed
    ]
    if not candidates:
        return HandlerRegistry([ECHO])
    problems = await agent_problems(paths)
    handlers = [ECHO]
    for adapter in candidates:
        if problems[adapter.name] is None:
            runner = AgentRunner(adapter, paths)
            handlers.append(
                LocalHandler(adapter.job_type, runner, timeout_for=AgentRunner.timeout_for)
            )
    return HandlerRegistry(handlers)
