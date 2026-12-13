"""Agent adapters (ADR-0009/0010): Antigravity, Codex and OpenCode behind one interface."""

from ponki_worker.agents.antigravity import AntigravityAdapter
from ponki_worker.agents.base import AgentAdapter, AgentPaths, AgentRunner
from ponki_worker.agents.codex import CodexAdapter
from ponki_worker.agents.opencode import OpenCodeAdapter
from ponki_worker.agents.registry import agent_problems, build_registry

__all__ = [
    "AgentAdapter",
    "AgentPaths",
    "AgentRunner",
    "AntigravityAdapter",
    "CodexAdapter",
    "OpenCodeAdapter",
    "agent_problems",
    "build_registry",
]
