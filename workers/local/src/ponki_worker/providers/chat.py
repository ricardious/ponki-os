"""Questions through a single frozen chat adapter (text + images), with no API fallback."""

from ponki_contracts.quizzes import QuizQuestionRecord
from ponki_worker.agents.base import AgentAdapter, AgentPaths, AgentRunner
from ponki_worker.multimodal.capabilities import ProviderCapabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    ordered_question_image_ids,
    parse_model_answer,
)

_MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/png": ".png",
}


class ChatProvider:
    capabilities = ProviderCapabilities(images=True, cancellation=True)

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

        staged_images: list[tuple[str, bytes]] = []
        if images:
            ordered_ids = ordered_question_image_ids(question) or list(images.keys())
            seen: set[str] = set()
            image_refs: list[str] = []
            for asset_id in [*ordered_ids, *images.keys()]:
                if asset_id in seen or asset_id not in images:
                    continue
                seen.add(asset_id)
                raw, mime = images[asset_id]
                if not raw or mime == "image/svg+xml":
                    continue
                ext = _MIME_EXT.get(mime.lower().split(";", 1)[0].strip(), ".png")
                idx = len(staged_images)
                staged_images.append((f"{asset_id}{ext}", raw))
                image_refs.append(f"- /workspace/image_{idx}{ext} ({asset_id})")
            if image_refs:
                parts.append(
                    "Imágenes adjuntas de la pregunta en /workspace "
                    "(inspecciónalas antes de responder):\n" + "\n".join(image_refs)
                )

        # DirectRunner enforces the shorter per-question deadline via asyncio.timeout.
        timeout_int = min(3600, max(60, int(timeout_seconds or 120)))
        if staged_images:
            output = await self.runner.run_local(
                "\n\n".join(parts), timeout_seconds=timeout_int, images=staged_images
            )
        else:
            output = await self.runner.run_local("\n\n".join(parts), timeout_seconds=timeout_int)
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
