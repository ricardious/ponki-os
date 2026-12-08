"""Codex provider reusing ``CodexAdapter`` with scoped MCP & sandbox support (ADR-0009/0027)."""

import asyncio
import json
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from ponki_contracts.benchmarks import BenchmarkQuestionRecord
from ponki_worker.agents.base import AgentOutput, AgentPaths, AgentRunner
from ponki_worker.agents.codex import CodexAdapter, native_binary
from ponki_worker.multimodal.capabilities import resolve_capabilities
from ponki_worker.providers.base import (
    SYSTEM_INSTRUCTIONS,
    ProviderAnswer,
    build_question_prompt,
    ordered_question_image_ids,
    parse_model_answer,
)

RunCodexFn = Callable[[str, int, list[Path]], Awaitable[AgentOutput]]


def codex_version() -> str | None:
    binary = native_binary()
    if binary is None:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - verified native binary, fixed args
            [str(binary), "--version"], capture_output=True, text=True, timeout=10, check=True
        )
        return done.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def build_codex_mcp_args(
    *, ipc_socket: Path, ipc_token: str, server_name: str = "moodle_benchmark"
) -> list[str]:
    """Build verified ``codex -c`` TOML config overrides for a scoped STDIO MCP server."""
    cmd_json = json.dumps(
        [
            sys.executable,
            "-m",
            "ponki_worker.integrations.moodle.mcp_server",
            "--socket",
            str(ipc_socket),
            "--transport",
            "stdio",
        ]
    )
    env_toml = (
        f"{{PONKI_MOODLE_IPC_SOCKET={json.dumps(str(ipc_socket))}, "
        f"PONKI_MOODLE_IPC_TOKEN={json.dumps(ipc_token)}}}"
    )
    return [
        "-c",
        f"mcp_servers.{server_name}.command={json.dumps(sys.executable)}",
        "-c",
        f"mcp_servers.{server_name}.args={cmd_json}",
        "-c",
        f"mcp_servers.{server_name}.env={env_toml}",
    ]


def build_codex_direct_args(
    *,
    model: str | None = None,
    image_paths: list[Path] | None = None,
    reasoning_effort: str = "low",
) -> list[str]:
    """Build verified ``codex exec`` flags for fast direct-mode single-shot inference."""
    args: list[str] = ["-c", f'model_reasoning_effort="{reasoning_effort}"']
    if model and model != "codex-default":
        args.extend(["-m", model])
    for img_path in image_paths or []:
        args.extend(["-i", str(img_path)])
    return args


class CodexProvider:
    """Reuses PonkiOS's ``CodexAdapter`` + ``AgentRunner`` for benchmark evaluation."""

    name = "codex"

    def __init__(
        self,
        paths: AgentPaths,
        *,
        model: str = "codex-default",
        ipc_socket: Path | None = None,
        ipc_token: str | None = None,
        run_fn: RunCodexFn | None = None,
    ) -> None:
        self.paths = paths
        self.adapter = CodexAdapter(paths)
        self.model = model
        self.capabilities = resolve_capabilities("codex", model)
        self._ipc_socket = ipc_socket
        self._ipc_token = ipc_token
        self._run_fn = run_fn
        self._history: list[str] = []
        self._cancel_event = asyncio.Event()
        self._version: str | None = None

    def agent_version(self) -> str | None:
        if self._version is None:
            self._version = codex_version()
        return self._version

    async def solve(
        self,
        question: BenchmarkQuestionRecord,
        *,
        images: dict[str, tuple[bytes, str]] | None = None,
        timeout_seconds: float | None = None,
        cumulative: bool = False,
        prompt_override: str | None = None,
    ) -> ProviderAnswer:
        self._cancel_event.clear()
        question_prompt = (
            prompt_override if prompt_override is not None else build_question_prompt(question)
        )
        prompt_parts = [SYSTEM_INSTRUCTIONS]
        if cumulative and self._history:
            prompt_parts.append(
                "Previous questions/answers in this session:\n" + "\n".join(self._history[-6:])
            )
        prompt_parts.append(question_prompt)
        prompt = "\n\n".join(prompt_parts)

        timeout_int = max(60, int(timeout_seconds or 120))
        with tempfile.TemporaryDirectory(prefix="ponki-codex-bench-") as tmp_str:
            tmp_dir = Path(tmp_str)
            image_paths: list[Path] = []
            if images and self.capabilities.images:
                ordered_ids = ordered_question_image_ids(question) or list(images.keys())
                seen: set[str] = set()
                for asset_id in [*ordered_ids, *images.keys()]:
                    if asset_id in seen or asset_id not in images:
                        continue
                    seen.add(asset_id)
                    raw, mime = images[asset_id]
                    if mime != "image/svg+xml":
                        ext = ".png" if "png" in mime else (".jpg" if "jpeg" in mime else ".webp")
                        p = tmp_dir / f"{asset_id}{ext}"
                        p.write_bytes(raw)
                        image_paths.append(p)

            if self._run_fn is not None:
                output = await self._run_fn(prompt, timeout_int, image_paths)
            else:
                runner = AgentRunner(self.adapter, self.paths)
                output = await runner.run_local(prompt, timeout_seconds=timeout_int)

        selected, text, fields, parse_err = parse_model_answer(question, output.summary)
        if cumulative:
            self._history.append(f"Q({question.question_id}) -> {output.summary[:400]}")

        return ProviderAnswer(
            question_id=question.question_id,
            selected=selected,
            text=text,
            fields=fields,
            raw_response=output.summary,
            input_tokens=output.usage.input_tokens if output.usage else None,
            output_tokens=output.usage.output_tokens if output.usage else None,
            agent_version=self.agent_version(),
            parse_error=parse_err,
        )

    async def cancel(self) -> None:
        self._cancel_event.set()

    async def close(self) -> None:
        self._history.clear()
