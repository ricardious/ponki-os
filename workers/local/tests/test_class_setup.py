"""The guided page gives the token only to an extension that holds this run's secret."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

from ponki_worker.classes.setup import PATH, SetupPage, extension_folder, guide
from ponki_worker.errors import ConfigurationError

TOKEN = "t" * 43
EXTENSION = "chrome-extension://abcdefghijklmnop"


@pytest.fixture
def page():
    page = SetupPage(token=TOKEN, receiver_port=8765, folder=Path("/home/<me>/ponki-meet"))
    server = page.serve()
    yield page
    server.shutdown()
    server.server_close()


def post(page: SetupPage, name: str, body: object = None, **headers: str) -> httpx.Response:
    sent = {
        "Authorization": f"Bearer {page.secret}",
        "Origin": EXTENSION if name == "pair" else f"http://127.0.0.1:{page.port}",
        "Content-Type": "application/json",
    } | headers
    url = f"http://127.0.0.1:{page.port}{PATH}/{name}"
    return httpx.post(url, content=json.dumps(body or {}), headers=sent, trust_env=False)


def test_the_page_shows_the_folder_and_no_secrets(page: SetupPage) -> None:
    shown = httpx.get(f"http://127.0.0.1:{page.port}{PATH}", trust_env=False)
    assert shown.status_code == 200
    assert "/home/&lt;me&gt;/ponki-meet" in shown.text
    assert "{{" not in shown.text
    assert TOKEN not in shown.text
    assert page.secret not in shown.text
    policy = shown.headers["content-security-policy"]
    assert "default-src 'none'" in policy
    assert page.nonce in policy


def test_the_extension_gets_the_token(page: SetupPage) -> None:
    answer = post(page, "pair")
    assert answer.json() == {"token": TOKEN, "port": 8765}
    assert page.paired


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Authorization": "Bearer wrong"}, 401),
        ({"Origin": "https://evil.example"}, 403),
        ({"Origin": ""}, 403),
        ({"Host": "evil.example"}, 403),
        ({"Content-Type": "text/plain"}, 415),
    ],
)
def test_nobody_else_gets_the_token(page: SetupPage, headers: dict[str, str], status: int) -> None:
    answer = post(page, "pair", **headers)
    assert answer.status_code == status
    assert TOKEN not in answer.text
    assert not page.paired


def test_the_page_itself_cannot_read_the_token(page: SetupPage) -> None:
    assert post(page, "pair", Origin=f"http://127.0.0.1:{page.port}").status_code == 403


def test_trying_needs_a_meet_link_and_a_connected_extension(page: SetupPage) -> None:
    link = "https://meet.google.com/abc-defg-hij"
    assert post(page, "finish", {"link": link}).status_code == 400
    post(page, "pair")
    assert post(page, "finish", {"link": "https://evil.example/abc-defg-hij"}).status_code == 400
    assert post(page, "finish", {"link": 5}).status_code == 400
    assert post(page, "finish", {"link": link}, Origin=EXTENSION).status_code == 403
    assert not page.finished.is_set()
    assert post(page, "finish", {"link": link}).status_code == 200
    assert page.link == link
    assert page.finished.wait(2)


def test_the_server_stops_when_the_owner_finishes_or_leaves() -> None:
    page = SetupPage(token=TOKEN, receiver_port=8765, folder=Path("/x"))

    def owner(url: str) -> bool:
        assert url.endswith(f"{PATH}#{page.secret}")
        threading.Thread(target=post, args=(page, "finish", {"link": ""})).start()
        return True

    assert guide(page, owner, seconds=10)
    with pytest.raises(httpx.ConnectError):
        post(page, "pair")
    late = SetupPage(token=TOKEN, receiver_port=8765, folder=Path("/x"))
    assert not guide(late, lambda _: False, seconds=0.01)


def test_an_old_or_missing_extension_is_explained(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="not on this PC"):
        extension_folder(tmp_path)
    folder = tmp_path / "ponki-meet/extension"
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text("{}")
    with pytest.raises(ConfigurationError, match="too old"):
        extension_folder(tmp_path)
    (folder / "setup.js").write_text("")
    assert extension_folder(tmp_path) == folder
