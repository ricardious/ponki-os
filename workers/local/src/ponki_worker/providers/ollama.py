"""Ollama local HTTP provider over HTTPX."""

import base64
from typing import Any

import httpx

from ponki_contracts.benchmarks import BenchmarkQuestionRecord
from ponki_worker.multimodal.capabilities import resolve_capabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    ordered_question_image_ids,
    parse_model_answer,
)


class OllamaProvider:
    """Local Ollama Chat API adapter with explicit vision capability gating."""

    name = "ollama"

    def __init__(
        self,
        *,
        model: str,
        base_url: str = "http://127.0.0.1:11434",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not model:
            raise ValueError("Ollama model name is required")
        self.model = model
        self._base_url = base_url.rstrip("/")
        self.capabilities = resolve_capabilities("ollama", model)
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            transport=transport,
            follow_redirects=False,
        )
        self._history: list[dict[str, Any]] = []

    async def solve(
        self,
        question: BenchmarkQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        prompt = prompt_override if prompt_override is not None else build_question_prompt(question)
        user_msg: dict[str, Any] = {"role": "user", "content": prompt}
        if images and self.capabilities.images:
            encoded: list[str] = []
            ordered_ids = ordered_question_image_ids(question) or list(images.keys())
            seen: set[str] = set()
            for asset_id in [*ordered_ids, *images.keys()]:
                if asset_id in seen or asset_id not in images:
                    continue
                seen.add(asset_id)
                raw, mime = images[asset_id]
                if mime != "image/svg+xml":
                    encoded.append(base64.b64encode(raw).decode("ascii"))
            if encoded:
                user_msg["images"] = encoded

        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_INSTRUCTIONS}]
        if cumulative and self._history:
            messages.extend(self._history)
        messages.append(user_msg)

        resp = await self._client.post(
            "/api/chat",
            json={
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0},
            },
            timeout=timeout_seconds or 120.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Ollama provider HTTP {resp.status_code}")
        data = resp.json()
        raw_text = str((data.get("message") or {}).get("content") or "")
        in_tok = (
            data.get("prompt_eval_count")
            if isinstance(data.get("prompt_eval_count"), int)
            else None
        )
        out_tok = data.get("eval_count") if isinstance(data.get("eval_count"), int) else None
        selected, text, fields, parse_err = parse_model_answer(question, raw_text)
        if cumulative:
            self._history.append({"role": "user", "content": prompt})
            self._history.append({"role": "assistant", "content": raw_text})
        return ProviderAnswer(
            question_id=question.question_id,
            selected=selected,
            text=text,
            fields=fields,
            raw_response=raw_text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=0.0,
            cost_source="local_ollama",
            parse_error=parse_err,
        )

    async def cancel(self) -> None:
        return None

    async def close(self) -> None:
        await self._client.aclose()
