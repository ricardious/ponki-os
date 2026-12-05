"""Pure ASGI middleware (no BaseHTTPMiddleware): request id and request body limit."""

import re
import uuid
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ponki_api.errors import render_error
from ponki_contracts.auth import REQUEST_ID_HEADER
from ponki_contracts.common import MAX_REQUEST_BODY_BYTES
from ponki_contracts.errors import ErrorCode

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")


class RequestIdMiddleware:
    """Accept a well-formed ``X-Request-ID`` or generate one; echo it on every response."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get(REQUEST_ID_HEADER)
        request_id = (
            incoming if incoming and _REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex
        )
        scope.setdefault("state", {})["request_id"] = request_id

        async def send_with_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_id)


class BodySizeLimitMiddleware:
    """Reject bodies above ``max_bytes`` with 413 PAYLOAD_TOO_LARGE.

    Checks ``Content-Length`` first, then buffers at most ``max_bytes`` (64 KiB) so chunked
    bodies without a length are also bounded, and replays the buffered body downstream.
    """

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length")
        if declared is not None:
            try:
                too_large = int(declared) > self.max_bytes
            except ValueError:
                too_large = True
            if too_large:
                await self._reject(scope, receive, send)
                return

        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.max_bytes:
                await self._reject(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body = b"".join(chunks)
        replayed = False

        async def replay() -> Message:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = render_error(Request(scope, receive), ErrorCode.PAYLOAD_TOO_LARGE)
        response.headers["Connection"] = "close"
        await response(scope, receive, send)


class AllowlistCorsMiddleware:
    """Explicit-origin CORS for browser dashboards (ADR-0025). Emits nothing when empty."""

    def __init__(self, app: ASGIApp, allowed_origins: tuple[str, ...] = ()) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.allowed_origins:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        origin = headers.get("origin", "").strip()
        if origin not in self.allowed_origins:
            await self.app(scope, receive, send)
            return

        if scope["method"] == "OPTIONS" and headers.get("access-control-request-method"):
            response_headers = [
                (b"access-control-allow-origin", origin.encode("ascii")),
                (b"access-control-allow-methods", b"GET, POST, OPTIONS"),
                (
                    b"access-control-allow-headers",
                    b"Authorization, Content-Type, X-Request-ID",
                ),
                (b"access-control-max-age", b"600"),
                (b"vary", b"Origin"),
            ]
            await send({"type": "http.response.start", "status": 204, "headers": response_headers})
            await send({"type": "http.response.body", "body": b""})
            return

        async def send_with_cors(message: Message) -> None:
            if message["type"] == "http.response.start":
                mutable = MutableHeaders(scope=message)
                mutable["Access-Control-Allow-Origin"] = origin
                mutable["Access-Control-Expose-Headers"] = REQUEST_ID_HEADER
                existing_vary = mutable.get("Vary")
                if not existing_vary:
                    mutable["Vary"] = "Origin"
                elif "origin" not in existing_vary.lower():
                    mutable["Vary"] = f"{existing_vary}, Origin"
            await send(message)

        await self.app(scope, receive, send_with_cors)


def middleware_stack(
    *, cors_origins: tuple[str, ...] = ()
) -> list[tuple[type[Any], dict[str, Any]]]:
    """Innermost first, as passed to ``app.add_middleware`` in order."""
    stack: list[tuple[type[Any], dict[str, Any]]] = [
        (BodySizeLimitMiddleware, {}),
        (RequestIdMiddleware, {}),
    ]
    if cors_origins:
        stack.append((AllowlistCorsMiddleware, {"allowed_origins": cors_origins}))
    return stack
