"""OpenCode provider reusing ``OpenCodeAdapter`` with persistent ``opencode serve`` support.

Verified flags on installed ``opencode v2.4.5``:
    opencode serve --hostname 127.0.0.1 --port <port>
Generates MCP config programmatically via ``OPENCODE_CONFIG_CONTENT`` (never modifies
the user's personal OpenCode config) and avoids spawning a new process per question.
"""

import asyncio
import json
import os
import socket
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from ponki_contracts.benchmarks import BenchmarkQuestionRecord
from ponki_worker.agents.base import AgentPaths, AgentRunner
from ponki_worker.agents.opencode import OpenCodeAdapter, version
from ponki_worker.multimodal.capabilities import resolve_capabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    ordered_question_image_ids,
    parse_model_answer,
)


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def build_opencode_mcp_config(
    *,
    model: str,
    ipc_socket: Path | None = None,
    ipc_token: str | None = None,
) -> dict[str, Any]:
    """Programmatic OpenCode config enabling ONLY the scoped Moodle Benchmark MCP server."""
    cfg: dict[str, Any] = {
        "autoupdate": False,
        "share": "disabled",
        "model": model,
        "small_model": model,
        "permission": {"*": "deny"},
    }
    if ipc_socket is not None and ipc_token:
        cfg["mcp"] = {
            "moodle-benchmark": {
                "type": "local",
                "command": [
                    sys.executable,
                    "-m",
                    "ponki_worker.integrations.moodle.mcp_server",
                    "--socket",
                    str(ipc_socket),
                    "--transport",
                    "stdio",
                ],
                "environment": {
                    "PONKI_MOODLE_IPC_SOCKET": str(ipc_socket),
                    "PONKI_MOODLE_IPC_TOKEN": ipc_token,
                },
                "enabled": True,
            }
        }
    return cfg


class OpenCodeProvider:
    """Persistent OpenCode server manager + sandboxed ``AgentRunner`` fallback."""

    name = "opencode"

    def __init__(
        self,
        paths: AgentPaths,
        *,
        model: str,
        ipc_socket: Path | None = None,
        ipc_token: str | None = None,
        use_persistent_server: bool = True,
        server_base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.paths = paths
        self.adapter = OpenCodeAdapter(paths)
        self.model = model
        self.capabilities = resolve_capabilities("opencode", model)
        self._ipc_socket = ipc_socket
        self._ipc_token = ipc_token
        self._use_server = use_persistent_server
        self._server_url = server_base_url
        self._proc: asyncio.subprocess.Process | None = None
        self._client: httpx.AsyncClient | None = None
        self._transport = transport
        self._session_id: str | None = None
        self._version: str | None = None
        self._cleanup_tasks: set[asyncio.Task[None]] = set()

    def agent_version(self) -> str | None:
        if self._version is None:
            binary = self.adapter.binary()
            self._version = version(binary) if binary else None
        return self._version

    async def start_server(self) -> str:
        """Start an isolated persistent ``opencode serve`` bound strictly to 127.0.0.1."""
        if self._server_url:
            if self._client is None:
                self._client = httpx.AsyncClient(
                    base_url=self._server_url.rstrip("/"),
                    transport=self._transport,
                    timeout=60.0,
                )
            return self._server_url

        binary = self.adapter.binary()
        if binary is None:
            raise FileNotFoundError("opencode binary not found")
        port = _pick_free_port()
        cfg = build_opencode_mcp_config(
            model=self.model, ipc_socket=self._ipc_socket, ipc_token=self._ipc_token
        )
        env = {
            **os.environ,
            "XDG_DATA_HOME": str(self.paths.session("opencode")),
            "OPENCODE_CONFIG_CONTENT": json.dumps(cfg),
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        }
        self._proc = await asyncio.create_subprocess_exec(
            str(binary),
            "serve",
            "--hostname",
            "127.0.0.1",
            "--port",
            str(port),
            env=env,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        self._server_url = f"http://127.0.0.1:{port}"
        self._client = httpx.AsyncClient(
            base_url=self._server_url, transport=self._transport, timeout=60.0
        )
        await self._wait_healthy()
        return self._server_url

    async def _wait_healthy(self, timeout_seconds: float = 15.0) -> None:
        client = self._client
        if client is None:
            raise RuntimeError("opencode HTTP client not initialized")
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        delay = 0.05
        while asyncio.get_running_loop().time() < deadline:
            for path in ("/global/health", "/health", "/session"):
                try:
                    resp = await client.get(path, timeout=2.0)
                    if resp.status_code < 500:
                        return
                except httpx.HTTPError:
                    pass
            await asyncio.sleep(delay)
            delay = min(0.2, delay * 1.5)
        raise RuntimeError("opencode persistent server failed health check")

    async def _ensure_session(self, *, cumulative: bool) -> str:
        client = self._client
        if client is None:
            raise RuntimeError("opencode HTTP client not initialized")
        if cumulative and self._session_id:
            return self._session_id
        resp = await client.post("/session", json={"title": "ponki-benchmark"})
        if resp.status_code >= 400:
            raise RuntimeError(f"opencode create session failed HTTP {resp.status_code}")
        data = resp.json()
        sid = str(data.get("id") or data.get("sessionID") or "")
        if not sid:
            raise RuntimeError("opencode did not return session id")
        if cumulative:
            self._session_id = sid
        return sid

    def _schedule_session_delete(self, sid: str) -> None:
        client = self._client
        if client is None:
            return

        async def _delete() -> None:
            with suppress(httpx.HTTPError, RuntimeError):
                await client.delete(f"/session/{sid}", timeout=3.0)

        task = asyncio.create_task(_delete())
        self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def solve(
        self,
        question: BenchmarkQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        question_prompt = (
            prompt_override if prompt_override is not None else build_question_prompt(question)
        )
        prompt = f"{SYSTEM_INSTRUCTIONS}\n\n{question_prompt}"
        if self._use_server or self._server_url:
            await self.start_server()
            client = self._client
            if client is None:
                raise RuntimeError("opencode HTTP client not initialized")
            sid = await self._ensure_session(cumulative=cumulative)
            parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            if images and self.capabilities.images:
                import base64

                ordered_ids = ordered_question_image_ids(question) or list(images.keys())
                seen: set[str] = set()
                for asset_id in [*ordered_ids, *images.keys()]:
                    if asset_id in seen or asset_id not in images:
                        continue
                    seen.add(asset_id)
                    raw, mime = images[asset_id]
                    if mime != "image/svg+xml":
                        b64 = base64.b64encode(raw).decode("ascii")
                        parts.append(
                            {
                                "type": "file",
                                "mime": mime,
                                "filename": f"{asset_id}.png",
                                "url": f"data:{mime};base64,{b64}",
                            }
                        )
            resp = await client.post(
                f"/session/{sid}/message",
                json={"parts": parts},
                timeout=timeout_seconds or 60.0,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"opencode prompt failed HTTP {resp.status_code}")
            body = resp.json()
            text_chunks: list[str] = []
            for part in body.get("parts") or []:
                if (
                    isinstance(part, dict)
                    and part.get("type") == "text"
                    and isinstance(part.get("text"), str)
                ):
                    text_chunks.append(part["text"])
            raw_text = "\n".join(text_chunks).strip() or str(body.get("text") or "")
            tokens = (body.get("info") or {}).get("tokens") or {}
            in_tok = tokens.get("input") if isinstance(tokens.get("input"), int) else None
            out_tok = tokens.get("output") if isinstance(tokens.get("output"), int) else None
            selected, text, fields, parse_err = parse_model_answer(question, raw_text)
            if not cumulative:
                # Reap ephemeral session asynchronously so answer submission is not delayed.
                self._schedule_session_delete(sid)
            return ProviderAnswer(
                question_id=question.question_id,
                selected=selected,
                text=text,
                fields=fields,
                raw_response=raw_text,
                input_tokens=in_tok,
                output_tokens=out_tok,
                agent_version=self.agent_version(),
                parse_error=parse_err,
            )

        # Sandboxed AgentRunner fallback (ADR-0009)
        runner = AgentRunner(self.adapter, self.paths)
        out = await runner.run_local(prompt, timeout_seconds=max(60, int(timeout_seconds or 120)))
        selected, text, fields, parse_err = parse_model_answer(question, out.summary)
        return ProviderAnswer(
            question_id=question.question_id,
            selected=selected,
            text=text,
            fields=fields,
            raw_response=out.summary,
            input_tokens=out.usage.input_tokens if out.usage else None,
            output_tokens=out.usage.output_tokens if out.usage else None,
            agent_version=self.agent_version(),
            parse_error=parse_err,
        )

    async def cancel(self) -> None:
        if self._client is not None and self._session_id:
            with suppress(httpx.HTTPError):
                await self._client.post(f"/session/{self._session_id}/abort", timeout=3.0)

    async def close(self) -> None:
        if self._cleanup_tasks:
            await asyncio.gather(*list(self._cleanup_tasks), return_exceptions=True)
            self._cleanup_tasks.clear()
        if self._client is not None:
            if self._session_id:
                with suppress(httpx.HTTPError):
                    await self._client.delete(f"/session/{self._session_id}", timeout=3.0)
            await self._client.aclose()
            self._client = None
        if self._proc is not None:
            with suppress(ProcessLookupError):
                self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=5.0)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    self._proc.kill()
                await self._proc.wait()
            self._proc = None
        self._session_id = None
