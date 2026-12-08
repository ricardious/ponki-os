"""OpenAI & OpenAI-compatible Chat Completions direct provider over HTTPX."""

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


class OpenAIProvider:
    """Direct Chat Completions adapter with zero implicit retries during benchmarking."""

    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        max_tokens: int = 512,
        temperature: float = 0.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("OpenAI API key is required")
        if not model:
            raise ValueError("model name is required")
        self._api_key = api_key
        self.model = model
        self._base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.capabilities = resolve_capabilities("openai", model)
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            transport=transport,
            follow_redirects=False,
        )
        self._history: list[dict[str, Any]] = []
        self._cancelled = False

    def _build_user_content(
        self,
        question: BenchmarkQuestionRecord,
        prompt_text: str,
        images: dict[str, tuple[bytes, str]] | None,
    ) -> list[dict[str, Any]]:
        content: list[dict[str, Any]] = [{"type": "text", "text": prompt_text}]
        if not images or not self.capabilities.images:
            return content
        # Preserve image order across stem and options without leaking any Moodle URLs.
        ordered_ids = ordered_question_image_ids(question) or list(images.keys())
        seen: set[str] = set()
        for asset_id in [*ordered_ids, *images.keys()]:
            if asset_id in seen or asset_id not in images:
                continue
            seen.add(asset_id)
            raw, mime = images[asset_id]
            if mime == "image/svg+xml":
                content.append(
                    {
                        "type": "text",
                        "text": f"[SVG {asset_id}]:\n{raw.decode('utf-8', errors='replace')}",
                    }
                )
            else:
                b64 = base64.b64encode(raw).decode("ascii")
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64}"},
                    }
                )
        return content

    async def solve(
        self,
        question: BenchmarkQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        self._cancelled = False
        prompt_text = (
            prompt_override if prompt_override is not None else build_question_prompt(question)
        )
        user_content = self._build_user_content(question, prompt_text, images)
        messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_INSTRUCTIONS}]
        if cumulative and self._history:
            messages.extend(self._history)
        messages.append({"role": "user", "content": user_content})

        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if self.capabilities.structured_output:
            body["response_format"] = {"type": "json_object"}
        resp = await self._client.post(
            "/chat/completions",
            json=body,
            timeout=timeout_seconds or 60.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"OpenAI provider HTTP {resp.status_code}")
        data = resp.json()
        choices = data.get("choices") or []
        raw_text = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            raw_text = str(msg.get("content") or "")

        usage = data.get("usage") or {}
        in_tok = usage.get("prompt_tokens") if isinstance(usage.get("prompt_tokens"), int) else None
        out_tok = (
            usage.get("completion_tokens")
            if isinstance(usage.get("completion_tokens"), int)
            else None
        )
        selected, text, fields, parse_err = parse_model_answer(question, raw_text)
        if cumulative:
            self._history.append({"role": "user", "content": prompt_text})
            self._history.append({"role": "assistant", "content": raw_text})

        return ProviderAnswer(
            question_id=question.question_id,
            selected=selected,
            text=text,
            fields=fields,
            raw_response=raw_text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            parse_error=parse_err,
            cancellation_note="remote_api_may_finish_after_local_abort",
        )

    async def cancel(self) -> None:
        self._cancelled = True

    async def close(self) -> None:
        await self._client.aclose()
