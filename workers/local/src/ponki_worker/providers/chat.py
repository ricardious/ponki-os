"""Text questions through a single frozen chat adapter, with no API fallback."""

from ponki_contracts.quizzes import QuizQuestionRecord
from ponki_worker.agents.base import AgentAdapter, AgentPaths, AgentRunner
from ponki_worker.multimodal.capabilities import ProviderCapabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    parse_model_answer,
)


class ChatProvider:
    capabilities = ProviderCapabilities(cancellation=True)

    def __init__(self, adapter: AgentAdapter, paths: AgentPaths, model: str) -> None:
        self.adapter = adapter
        self.name = adapter.name
        self.model = model
        self.runner = AgentRunner(adapter, paths)
        self.history: list[str] = []

    async def solve(
        self,
        question: QuizQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        parts = [SYSTEM_INSTRUCTIONS]
        if cumulative:
            parts.extend(self.history[-6:])
        parts.append(prompt_override or build_question_prompt(question))
        # DirectRunner enforces the shorter per-question deadline via asyncio.timeout.
        output = await self.runner.run_local(
            "\n\n".join(parts), timeout_seconds=min(3600, max(60, int(timeout_seconds or 120)))
        )
        selected, text, fields, error = parse_model_answer(question, output.summary)
        if cumulative and output.complete:
            self.history.append(f"Q({question.question_id}) -> {output.summary[:400]}")
        return ProviderAnswer(
            question_id=question.question_id,
            selected=selected if output.complete else [],
            text=text if output.complete else None,
            fields=fields if output.complete else {},
            raw_response=output.summary,
            parse_error=error if output.complete else "Incomplete agent output",
            input_tokens=output.usage.input_tokens if output.usage else None,
            output_tokens=output.usage.output_tokens if output.usage else None,
        )

    async def cancel(self) -> None:
        # The runner is awaited inline, so task cancellation already reaches its sandbox.
        pass

    async def close(self) -> None:
        self.history.clear()
