"""A local page that guides the Ponki Meet installation and connects it (ADR-0034).

It listens on 127.0.0.1 only while ``ponki classes setup`` runs. The page holds a one-run secret
in its address fragment; only an extension that presents it gets the receiver's token.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from ponki_worker.classes.schedule import LINK
from ponki_worker.errors import ConfigurationError

PATH = "/ponki-meet"
MAX_BODY = 4096


def extension_folder(home: Path) -> Path:
    folder = home / "ponki-meet" / "extension"
    if not (folder / "manifest.json").is_file():
        raise ConfigurationError("the extension is not on this PC; run: ./install.sh --meet")
    if not (folder / "setup.js").is_file():
        raise ConfigurationError("the extension is too old for this; run: ./install.sh --meet")
    return folder


@dataclass
class SetupPage:
    token: str
    receiver_port: int
    folder: Path
    secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    paired: bool = False
    link: str = ""  # a meeting to try, chosen on the page
    finished: threading.Event = field(default_factory=threading.Event)
    port: int = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{PATH}#{self.secret}"

    def html(self) -> str:
        page = files("ponki_worker.classes").joinpath("setup.html").read_text(encoding="utf-8")
        return page.replace("{{nonce}}", self.nonce).replace("{{folder}}", escape(str(self.folder)))

    def post(
        self, path: str, headers: dict[str, str], body: bytes
    ) -> tuple[int, dict[str, object]]:
        given = headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), self.secret.encode()):
            return 401, {}
        if headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return 415, {}
        origin = headers.get("origin", "")
        if path == f"{PATH}/pair":
            if not origin.startswith("chrome-extension://"):
                return 403, {}  # the page itself must not be able to read the token
            self.paired = True
            return 200, {"token": self.token, "port": self.receiver_port}
        if path != f"{PATH}/finish":
            return 404, {}
        if origin != f"http://127.0.0.1:{self.port}":
            return 403, {}
        try:
            link = json.loads(body)["link"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            return 400, {}
        if link and not (self.paired and LINK.fullmatch(link)):
            return 400, {}
        self.link = link
        return 200, {}

    def serve(self) -> ThreadingHTTPServer:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(self))
        server.daemon_threads = True
        self.port = server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


def _handler(page: SetupPage) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_: object) -> None:
            """Nothing is logged: requests carry the secret."""

        def _send(self, status: int, content: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'none'; script-src 'nonce-{page.nonce}'; "
                f"style-src 'nonce-{page.nonce}'; connect-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(content)

        def _local(self) -> bool:
            if self.headers.get("Host", "") == f"127.0.0.1:{page.port}":
                return True
            self._send(403, b"{}")  # DNS rebinding
            return False

        def do_GET(self) -> None:
            if not self._local():
                return
            if self.path == PATH:
                self._send(200, page.html().encode(), "text/html; charset=utf-8")
            else:
                self._send(404, b"{}")

        def do_POST(self) -> None:
            if not self._local():
                return
            length = self.headers.get("Content-Length", "")
            if not (length.isascii() and length.isdigit()) or int(length) > MAX_BODY:
                self._send(413, b"{}")
                return
            headers = {name.lower(): value for name, value in self.headers.items()}
            status, answer = page.post(self.path, headers, self.rfile.read(int(length)))
            self._send(status, json.dumps(answer).encode())
            if status == 200 and self.path == f"{PATH}/finish":
                page.finished.set()  # only now: the program may end right after

    return Handler


def guide(page: SetupPage, open_page: Callable[[str], bool], *, seconds: float) -> bool:
    """Show the page and wait for the owner. ``False`` if nobody finished in time."""
    server = page.serve()
    try:
        open_page(page.url)
        return page.finished.wait(seconds)
    finally:
        server.shutdown()
        server.server_close()
