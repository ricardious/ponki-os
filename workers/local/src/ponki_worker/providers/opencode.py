"""OpenCode 2 standalone turns in a private profile, or an explicit HTTP bridge."""

import asyncio
import json
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx

from ponki_contracts.quizzes import QuizQuestionRecord
from ponki_worker.agents.base import (
    AgentOutput,
    AgentPaths,
    AgentRunner,
    json_events,
    read_auth,
    write_private,
)
from ponki_worker.agents.opencode import (
    OpenCodeAdapter,
    credential,
    permissions,
    supported,
    version,
)
from ponki_worker.multimodal.capabilities import resolve_capabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    ordered_question_image_ids,
    parse_model_answer,
)


def build_opencode_mcp_config(
    *,
    model: str,
    ipc_socket: Path | None = None,
    ipc_token: str | None = None,
) -> dict[str, Any]:
    """Programmatic OpenCode config enabling ONLY the scoped Moodle Quiz MCP server."""
    cfg: dict[str, Any] = {
        "autoupdate": False,
        "share": "disabled",
        "model": model,
        "small_model": model,
        "permissions": permissions(),
    }
    if ipc_socket is not None and ipc_token:
        cfg["mcp"] = {
            "moodle-quiz": {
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
    """Reuse a private profile across turns, with optional session continuity."""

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
        self._env: dict[str, str] = {}
        self._profile: tempfile.TemporaryDirectory[str] | None = None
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

    async def _prepare_profile(self) -> None:
        if self._env:
            return
        binary = self.adapter.binary()
        if binary is None or not await asyncio.to_thread(supported, binary):
            raise FileNotFoundError("OpenCode 2.x required")
        settings = self.adapter.settings()
        model = self.model
        if settings and settings.model == model and settings.variant:
            model += f"#{settings.variant}"
        cfg = build_opencode_mcp_config(
            model=model, ipc_socket=self._ipc_socket, ipc_token=self._ipc_token
        )
        provider = self.model.split("/", 1)[0]
        account = credential(read_auth(self.adapter.auth_file), provider)
        if not account:
            raise RuntimeError("OpenCode integration missing for selected provider")
        self._profile = tempfile.TemporaryDirectory(prefix="ponki-oc-")
        env = {
            "HOME": self._profile.name,
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "OPENCODE_CONFIG_CONTENT": json.dumps(cfg),
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_LSP_DOWNLOAD": "1",
            "OPENCODE_DISABLE_MODELS_FETCH": "1",
            "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        }
        importer = await asyncio.create_subprocess_exec(
            str(binary),
            "auth",
            "import",
            "--standalone",
            cwd=self._profile.name,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await asyncio.wait_for(importer.communicate(json.dumps([account]).encode()), timeout=20)
        finally:
            if importer.returncode is None:
                importer.kill()
                await importer.wait()
        if importer.returncode:
            raise RuntimeError("OpenCode credential import failed")
        self._env = env
        self._selected_model = model

    async def _turn(
        self,
        prompt: str,
        images: list[tuple[bytes, str]],
        *,
        cumulative: bool,
        timeout_seconds: float,
    ) -> AgentOutput:
        await self._prepare_profile()
        binary = self.adapter.binary()
        if not binary or not self._profile:
            raise RuntimeError("OpenCode profile unavailable")
        args = [str(binary), "run", "--standalone", "--format", "json", "--title", "ponki-quiz"]
        args.extend(["--model", self._selected_model])
        if cumulative and self._session_id:
            args.extend(["--session", self._session_id])
        with tempfile.TemporaryDirectory(dir=self._profile.name) as folder:
            for index, (raw, mime) in enumerate(images):
                extension = {"image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}.get(
                    mime, "png"
                )
                path = Path(folder) / f"attachment-{index}.{extension}"
                write_private(path, raw)
                args.extend(["--file", str(path)])
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=self._profile.name,
                env=self._env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._proc = proc
            try:
                stdout, _ = await asyncio.wait_for(
                    proc.communicate(prompt.encode()), timeout=timeout_seconds
                )
            finally:
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
                self._proc = None
        result = self.adapter.parse(stdout)
        if proc.returncode or not result or not result.complete:
            raise RuntimeError("OpenCode did not return a complete response")
        if cumulative:
            for event in json_events(stdout):
                if isinstance(event.get("sessionID"), str):
                    self._session_id = event["sessionID"]
                    break
        return result

    async def _ensure_session(self, *, cumulative: bool) -> str:
        client = self._client
        if client is None:
            raise RuntimeError("opencode HTTP client not initialized")
        if cumulative and self._session_id:
            return self._session_id
        resp = await client.post("/session", json={"title": "ponki-quiz"})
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
        question: QuizQuestionRecord,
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
        if self._server_url:
            if self._client is None:
                self._client = httpx.AsyncClient(
                    base_url=self._server_url.rstrip("/"), transport=self._transport, timeout=60
                )
            client = self._client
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
            message: dict[str, Any] = {"parts": parts}
            settings = self.adapter.settings()
            if settings and settings.model == self.model and settings.variant:
                message["variant"] = settings.variant
            resp = await client.post(
                f"/session/{sid}/message",
                json=message,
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

        if self._use_server:
            attachments = []
            if images and self.capabilities.images:
                ids = ordered_question_image_ids(question) or list(images)
                attachments = [
                    images[i]
                    for i in dict.fromkeys(ids)
                    if i in images and images[i][1] != "image/svg+xml"
                ]
            out = await self._turn(
                prompt, attachments, cumulative=cumulative, timeout_seconds=timeout_seconds or 60
            )
        else:
            runner = AgentRunner(self.adapter, self.paths)
            out = await runner.run_local(
                prompt, timeout_seconds=max(60, int(timeout_seconds or 120))
            )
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
        if self._proc and self._proc.returncode is None:
            with suppress(ProcessLookupError):
                self._proc.terminate()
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
        if self._profile is not None:
            self._profile.cleanup()
            self._profile = None
            self._env = {}
        self._session_id = None
