"""Authenticated Unix Domain Socket IPC bridge between sandboxed MCP and trusted MoodleService.

The sandboxed MCP process never receives Moodle credentials, cookies, tokens, or access to
the full Worker. It holds only a per-run socket path + random nonce and can call the
explicitly allowlisted ``MoodleService`` methods for its single authorized attempt.
"""

import asyncio
import base64
import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

from ponki_worker.integrations.moodle.errors import MoodleError
from ponki_worker.integrations.moodle.service import MoodleService

_ALLOWED_METHODS = frozenset(
    {
        "quiz_info",
        "quiz_start",
        "quiz_status",
        "get_question",
        "get_image",
        "get_remaining_time",
        "submit_answer",
        "answer_and_next",
        "skip_question",
        "quiz_finish",
        "quiz_results",
        "quiz_command",
    }
)


class MoodleIpcServer:
    """Trusted host-side Unix socket server wrapping one ``MoodleService`` instance."""

    def __init__(self, service: MoodleService, socket_path: Path) -> None:
        self.service = service
        self.socket_path = socket_path
        self.token = secrets.token_urlsafe(32)
        self._server: asyncio.AbstractServer | None = None

    async def start(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.socket_path.exists():
            self.socket_path.unlink()
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self.socket_path)
        )
        os.chmod(self.socket_path, 0o600)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self.socket_path.exists():
            self.socket_path.unlink(missing_ok=True)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=30.0)
            if not line:
                return
            req = json.loads(line.decode("utf-8"))
            if not isinstance(req, dict) or not hmac.compare_digest(
                str(req.get("token") or ""), self.token
            ):
                resp: dict[str, Any] = {"ok": False, "error": "unauthorized"}
            else:
                method = str(req.get("method") or "")
                params = req.get("params") or {}
                resp = await self._dispatch(method, params)
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as exc:
            err_payload = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            try:
                writer.write((json.dumps(err_payload) + "\n").encode("utf-8"))
                await writer.drain()
            except OSError:
                pass
        finally:
            writer.close()

    async def _dispatch(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method not in _ALLOWED_METHODS:
            return {"ok": False, "error": f"method {method!r} not allowed"}
        self.service.mcp_calls += 1
        try:
            if method == "quiz_info":
                return {"ok": True, "result": await self.service.quiz_info()}
            if method == "quiz_start":
                return {"ok": True, "result": await self.service.quiz_start()}
            if method == "quiz_status":
                return {"ok": True, "result": await self.service.quiz_status()}
            if method == "get_question":
                q = await self.service.read_question()
                return {"ok": True, "result": q.model_dump(mode="json") if q else None}
            if method == "get_image":
                asset_id = str(params.get("asset_id") or "")
                found = self.service.get_image_asset(asset_id)
                if found is None:
                    return {"ok": False, "error": "image asset not found"}
                raw, meta = found
                return {
                    "ok": True,
                    "result": {
                        "asset_id": meta.asset_id,
                        "mime_type": meta.mime_type,
                        "sha256": meta.sha256,
                        "width": meta.width,
                        "height": meta.height,
                        "data_b64": base64.b64encode(raw).decode("ascii"),
                    },
                }
            if method == "get_remaining_time":
                return {"ok": True, "result": {"remaining_ms": await self.service.remaining_time()}}
            if method == "submit_answer":
                return {
                    "ok": True,
                    "result": await self.service.submit_answer(
                        question_id=str(params.get("question_id") or ""),
                        selected=params.get("selected"),
                        text=params.get("text"),
                        fields=params.get("fields"),
                    ),
                }
            if method == "answer_and_next":
                return {
                    "ok": True,
                    "result": await self.service.answer_and_next(
                        question_id=str(params.get("question_id") or ""),
                        selected=params.get("selected"),
                        text=params.get("text"),
                        fields=params.get("fields"),
                    ),
                }
            if method == "skip_question":
                return {"ok": True, "result": await self.service.skip_question()}
            if method == "quiz_finish":
                return {"ok": True, "result": await self.service.finish_quiz()}
            if method == "quiz_results":
                return {"ok": True, "result": await self.service.quiz_results()}
            if method == "quiz_command":
                return {
                    "ok": True,
                    "result": await self.service.quiz_command(params.get("command") or ""),
                }
        except MoodleError as exc:
            return {"ok": False, "code": exc.code, "error": str(exc)}
        return {"ok": False, "error": "unhandled method"}


class MoodleIpcClient:
    """Client used inside the sandboxed MCP process to reach ``MoodleIpcServer``."""

    def __init__(self, socket_path: Path, token: str) -> None:
        self.socket_path = socket_path
        self.token = token

    async def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        reader, writer = await asyncio.open_unix_connection(str(self.socket_path))
        try:
            payload = {"token": self.token, "method": method, "params": params or {}}
            writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
            raw = await asyncio.wait_for(reader.readline(), timeout=30.0)
            resp = json.loads(raw.decode("utf-8"))
            if not resp.get("ok"):
                raise MoodleError(
                    str(resp.get("code") or "E_UNKNOWN_ACTION"), str(resp.get("error"))
                )
            return resp.get("result")
        finally:
            writer.close()
