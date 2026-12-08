"""Scoped Multimodal MCP Server adapted from MoodleSolver ``mcp_server.py`` (MIT License).

Uses the official Python MCP SDK (``mcp.server.fastmcp.FastMCP`` + ``ImageContent`` /
``TextContent``). Zero module-level global state: every server instance is bound to one
authorized ``MoodleService`` (direct or over authenticated Unix Domain Socket IPC).
Supports STDIO (default) and Streamable HTTP transports.
"""

import argparse
import base64
import json
import os
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ImageContent, TextContent

from ponki_contracts.benchmarks import BenchmarkQuestionRecord
from ponki_worker.integrations.moodle.errors import MoodleError
from ponki_worker.integrations.moodle.ipc import MoodleIpcClient
from ponki_worker.integrations.moodle.service import MoodleService


def text_block(value: str) -> TextContent:
    return TextContent(type="text", text=value)


def image_block(data: bytes, mime: str) -> ImageContent:
    return ImageContent(
        type="image",
        data=base64.b64encode(data).decode("ascii"),
        mimeType=mime,
    )


class _IpcBackedAdapter:
    """Exposes the same async methods as ``MoodleService`` over ``MoodleIpcClient``."""

    def __init__(self, ipc: MoodleIpcClient) -> None:
        self._ipc = ipc

    async def quiz_info(self) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_info"))

    async def quiz_start(self) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_start"))

    async def quiz_status(self) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_status"))

    async def read_question(self) -> BenchmarkQuestionRecord | None:
        raw = await self._ipc.call("get_question")
        return BenchmarkQuestionRecord.model_validate(raw) if raw else None

    async def get_image_bytes(self, asset_id: str) -> tuple[bytes, str] | None:
        try:
            data = await self._ipc.call("get_image", {"asset_id": asset_id})
            return base64.b64decode(data["data_b64"]), str(data["mime_type"])
        except MoodleError:
            return None

    async def remaining_time(self) -> int | None:
        res = await self._ipc.call("get_remaining_time")
        return res.get("remaining_ms")

    async def submit_answer(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return dict(
            await self._ipc.call(
                "submit_answer",
                {"question_id": question_id, "selected": selected, "text": text, "fields": fields},
            )
        )

    async def answer_and_next(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return dict(
            await self._ipc.call(
                "answer_and_next",
                {"question_id": question_id, "selected": selected, "text": text, "fields": fields},
            )
        )

    async def skip_question(self) -> dict[str, Any]:
        return dict(await self._ipc.call("skip_question"))

    async def finish_quiz(self) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_finish"))

    async def quiz_results(self) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_results"))

    async def quiz_command(self, command: str) -> dict[str, Any]:
        return dict(await self._ipc.call("quiz_command", {"command": command}))


class _DirectServiceAdapter:
    """Thin wrapper around an in-process ``MoodleService`` counting MCP tool calls."""

    def __init__(self, service: MoodleService) -> None:
        self._svc = service

    async def quiz_info(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.quiz_info()

    async def quiz_start(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.quiz_start()

    async def quiz_status(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.quiz_status()

    async def read_question(self) -> BenchmarkQuestionRecord | None:
        self._svc.mcp_calls += 1
        return await self._svc.read_question()

    async def get_image_bytes(self, asset_id: str) -> tuple[bytes, str] | None:
        self._svc.mcp_calls += 1
        found = self._svc.get_image_asset(asset_id)
        return (found[0], found[1].mime_type) if found else None

    async def remaining_time(self) -> int | None:
        self._svc.mcp_calls += 1
        return await self._svc.remaining_time()

    async def submit_answer(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.submit_answer(
            question_id=question_id, selected=selected, text=text, fields=fields
        )

    async def answer_and_next(
        self,
        *,
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.answer_and_next(
            question_id=question_id, selected=selected, text=text, fields=fields
        )

    async def skip_question(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.skip_question()

    async def finish_quiz(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.finish_quiz()

    async def quiz_results(self) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.quiz_results()

    async def quiz_command(self, command: str) -> dict[str, Any]:
        self._svc.mcp_calls += 1
        return await self._svc.quiz_command(command)


REQUIRED_MCP_TOOLS: tuple[str, ...] = (
    "quiz_info",
    "quiz_start",
    "quiz_status",
    "get_question",
    "get_question_visual",
    "get_remaining_time",
    "get_image",
    "submit_answer",
    "answer_and_next",
    "skip_question",
    "quiz_finish",
    "quiz_results",
    "quiz_command",
)


def create_moodle_mcp_server(
    backend: MoodleService | MoodleIpcClient, *, name: str = "Moodle Benchmark"
) -> FastMCP:
    """Create a fresh, isolated FastMCP server bound exclusively to ``backend``.

    All 13 required lab tools delegate strictly to ``MoodleService`` without exposing
    credentials, arbitrary JS execution, or filesystem writes.
    """
    adapter: _DirectServiceAdapter | _IpcBackedAdapter = (
        _IpcBackedAdapter(backend)
        if isinstance(backend, MoodleIpcClient)
        else _DirectServiceAdapter(backend)
    )
    mcp = FastMCP(name)

    @mcp.tool()
    async def quiz_info() -> dict[str, Any]:
        """Get metadata for the authorized lab quiz."""
        return await adapter.quiz_info()

    @mcp.tool()
    async def quiz_start() -> dict[str, Any]:
        """Start or resume the authorized quiz attempt."""
        return await adapter.quiz_start()

    @mcp.tool()
    async def quiz_status() -> dict[str, Any]:
        """Get current attempt progress, page and timer status."""
        return await adapter.quiz_status()

    @mcp.tool()
    async def get_question() -> dict[str, Any]:
        """Get the current structured question (text, latex, tables, option IDs, asset IDs)."""
        question = await adapter.read_question()
        if question is None:
            return {"finished": True, "question": None}
        return question.model_dump(mode="json")

    @mcp.tool()
    async def get_question_visual() -> list[TextContent | ImageContent]:
        """Get the current question as ordered multimodal TextContent + ImageContent blocks.

        Preserves stem order, stem images, option IDs, option texts, and option images.
        """
        question = await adapter.read_question()
        if question is None:
            return [text_block(json.dumps({"finished": True, "question": None}))]

        blocks: list[TextContent | ImageContent] = [
            text_block(
                f"Question ID: {question.question_id}\n"
                f"Type: {question.question_type.value}\n"
                f"Remaining ms: {question.remaining_ms}"
            )
        ]

        # Ordered stem blocks
        for blk in question.content:
            if blk.type == "image" and blk.asset_id:
                loaded = await adapter.get_image_bytes(blk.asset_id)
                if loaded is not None:
                    raw, mime = loaded
                    if mime == "image/svg+xml":
                        svg_text = raw.decode("utf-8", errors="replace")
                        blocks.append(text_block(f"[SVG asset {blk.asset_id}]\n{svg_text}"))
                    else:
                        blocks.append(image_block(raw, mime))
                else:
                    blocks.append(text_block(f"[Image asset unavailable: {blk.asset_id}]"))
            elif blk.type == "latex":
                blocks.append(text_block(f"LaTeX: $${blk.value}$$"))
            elif blk.type == "table":
                blocks.append(text_block(f"Table:\n{blk.value}"))
            else:
                blocks.append(text_block(blk.value))

        # Ordered options with IDs and associated images
        for opt in question.options:
            blocks.append(text_block(f"Option {opt.id}:"))
            for blk in opt.content:
                if blk.type == "image" and blk.asset_id:
                    loaded = await adapter.get_image_bytes(blk.asset_id)
                    if loaded is not None:
                        raw, mime = loaded
                        if mime == "image/svg+xml":
                            blocks.append(text_block(raw.decode("utf-8", errors="replace")))
                        else:
                            blocks.append(image_block(raw, mime))
                elif blk.type == "latex":
                    blocks.append(text_block(f"LaTeX: $${blk.value}$$"))
                else:
                    blocks.append(text_block(blk.value))

        return blocks

    @mcp.tool()
    async def get_remaining_time() -> dict[str, Any]:
        """Get remaining Moodle exam time in milliseconds."""
        return {"remaining_ms": await adapter.remaining_time()}

    @mcp.tool()
    async def get_image(asset_id: str) -> list[TextContent | ImageContent]:
        """Fetch one authorized question/option image asset by its opaque asset_id."""
        loaded = await adapter.get_image_bytes(asset_id)
        if loaded is None:
            return [text_block(json.dumps({"error": "asset not found", "asset_id": asset_id}))]
        raw, mime = loaded
        if mime == "image/svg+xml":
            return [text_block(raw.decode("utf-8", errors="replace"))]
        return [text_block(f"asset_id={asset_id} mime={mime}"), image_block(raw, mime)]

    @mcp.tool()
    async def submit_answer(
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Validate and register an answer for the active question."""
        return await adapter.submit_answer(
            question_id=question_id, selected=selected, text=text, fields=fields
        )

    @mcp.tool()
    async def answer_and_next(
        question_id: str,
        selected: list[int] | None = None,
        text: str | None = None,
        fields: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Register the answer and advance to the next question in one MCP call."""
        return await adapter.answer_and_next(
            question_id=question_id, selected=selected, text=text, fields=fields
        )

    @mcp.tool()
    async def skip_question() -> dict[str, Any]:
        """Skip the current question and advance to the next question."""
        return await adapter.skip_question()

    @mcp.tool()
    async def quiz_finish() -> dict[str, Any]:
        """Submit and close the current quiz attempt."""
        return await adapter.finish_quiz()

    @mcp.tool()
    async def quiz_results() -> dict[str, Any]:
        """Fetch permitted results ONLY after quiz_finish has closed the attempt."""
        return await adapter.quiz_results()

    @mcp.tool()
    async def quiz_command(command: str) -> dict[str, Any]:
        """Execute a structured JSON protocol command (adapted from MoodleSolver JsonAPI)."""
        return await adapter.quiz_command(command)

    return mcp


def main(argv: list[str] | None = None) -> None:
    """Entrypoint for running the scoped MCP bridge over STDIO or Streamable HTTP."""
    parser = argparse.ArgumentParser(description="PonkiOS scoped Moodle Benchmark MCP server")
    parser.add_argument(
        "--socket",
        default=os.environ.get("PONKI_MOODLE_IPC_SOCKET", ""),
        help="Path to authenticated Unix Domain Socket IPC bridge.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default="stdio",
        help="MCP transport protocol.",
    )
    args = parser.parse_args(argv)
    token = os.environ.get("PONKI_MOODLE_IPC_TOKEN", "")
    if not args.socket or not token:
        raise SystemExit("PONKI_MOODLE_IPC_SOCKET and PONKI_MOODLE_IPC_TOKEN are required")
    client = MoodleIpcClient(Path(args.socket), token)
    server = create_moodle_mcp_server(client)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
