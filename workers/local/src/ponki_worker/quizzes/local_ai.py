"""Local exam routing, independent of remote lab job contracts."""

from dataclasses import dataclass
from enum import StrEnum

from ponki_contracts.quizzes import AIProviderName, QuizJobPayload
from ponki_worker.agents.antigravity import AntigravityAdapter
from ponki_worker.agents.base import AgentPaths
from ponki_worker.agents.menu import ChatMenu
from ponki_worker.agents.opencode import OpenCodeAdapter
from ponki_worker.integrations.moodle.session import LocalQuizDefaults
from ponki_worker.providers.chat import ChatProvider


class LocalAgent(StrEnum):
    ANTIGRAVITY = "antigravity"


class LocalExamPayload(QuizJobPayload):
    provider: AIProviderName | LocalAgent


@dataclass(frozen=True)
class ExamAI:
    provider: AIProviderName | LocalAgent
    model: str
    label: str
    override: ChatProvider | None = None


def resolve_exam_ai(paths: AgentPaths, defaults: LocalQuizDefaults) -> ExamAI:
    if not defaults.follow_chat:
        return ExamAI(
            defaults.provider,
            defaults.model,
            f"Independiente · {defaults.provider.value} · {defaults.model}",
        )
    menu = ChatMenu(paths)
    choice = menu.load()
    adapter = menu.adapter(choice)
    model = choice.model
    effort = choice.effort
    if isinstance(adapter, AntigravityAdapter):
        model = adapter.model()
        adapter = AntigravityAdapter(paths, model=model, effort=effort)
    elif isinstance(adapter, OpenCodeAdapter) and (profile := adapter.settings()):
        model = profile.model
        effort = profile.variant
    model = model or "default"
    name = adapter.name
    provider = LocalAgent.ANTIGRAVITY if name == "antigravity" else AIProviderName(name)
    label = f"Chat · {name} · {model} · esfuerzo {effort or 'predeterminado'}"
    return ExamAI(provider, model, label, ChatProvider(adapter, paths, model))
