from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from ponki_contracts.jobs import AgentRunPayload, AgentUsage
from ponki_worker import bot
from ponki_worker.academic import SnapshotStore
from ponki_worker.agents import (
    AgentPaths,
    AntigravityAdapter,
    CodexAdapter,
    OpenCodeAdapter,
    codex,
    menu,
)
from ponki_worker.agents.base import AgentOutput
from ponki_worker.agents.menu import ChatMenu
from ponki_worker.agents.opencode import OpenCodeSettings


@pytest.fixture
def chat(tmp_path, monkeypatch):
    for cls in (CodexAdapter, AntigravityAdapter, OpenCodeAdapter):
        monkeypatch.setattr(cls, "problem", lambda self: None)
    monkeypatch.setattr(menu, "google_info", lambda adapter, action: "")
    return ChatMenu(AgentPaths(tmp_path / "config", tmp_path / "data"))


def test_google_models_usage_and_arguments(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(AntigravityAdapter, "binary", lambda self: tmp_path / "agy")
    monkeypatch.setattr(
        menu,
        "google_info",
        lambda adapter, action: "gemini-3 available\nprivate@example.org 32% remaining\nsecret",
    )
    chat.screen("provider", "antigravity")
    assert chat.screen("model").options == ("default", "gemini-3")
    assert "32% restante" in chat.screen("usage").text
    assert "private" not in chat.screen("usage").text
    chat.screen("model", "gemini-3")
    chat.screen("effort", "max")
    _, adapter = ChatMenu(chat.paths).current()
    spec = adapter.spec(AgentRunPayload(prompt="test"), workspace=tmp_path, state=tmp_path)
    assert spec.argv[spec.argv.index("--effort") + 1] == "max"
    assert spec.argv[spec.argv.index("--model") + 1] == "gemini-3"
    assert chat.file.stat().st_mode & 0o777 == 0o600
    assert AntigravityAdapter(chat.paths).model() is None


def test_codex_and_rejected_changes(chat, monkeypatch, tmp_path):
    monkeypatch.setattr(codex, "native_binary", lambda: tmp_path / "codex")
    chat.screen("provider", "codex")
    chat.screen("model", "test-1")
    chat.screen("effort", "high")
    saved = chat.load()
    chat.screen("model", "--other-flag")
    chat.screen("effort", "max")
    chat.screen("provider", "opencode/unregistered")
    monkeypatch.setattr(AntigravityAdapter, "problem", lambda self: "unavailable")
    chat.screen("provider", "antigravity")
    assert chat.load() == saved
    _, adapter = chat.current()
    argv = adapter.spec(AgentRunPayload(prompt="test"), workspace=tmp_path, state=tmp_path).argv
    assert 'model_reasoning_effort="high"' in argv
    assert argv[argv.index("--model") + 1] == "test-1"
    chat.screen("model", "default")
    assert chat.load().model is chat.load().effort is None


def test_profiles_only_use_local_hosts(chat):
    oc = OpenCodeAdapter(chat.paths)
    for model, host in [
        ("a/one", "a.example.com"),
        ("a/two", "a.example.com"),
        ("b/three", "b.example.com"),
    ]:
        oc.save_settings(OpenCodeSettings(model=model, allowed_hosts={host}, variant="max"))
    assert "opencode/a" in chat.screen("provider").options
    chat.screen("provider", "opencode/a")
    assert chat.screen("model").options == ("a/one", "a/two")
    chat.screen("model", "a/one")
    chat.screen("model", "b/three")
    chat.screen("model", "a/other --host bad.example.com")
    chat.screen("effort", "low")
    name, adapter = chat.current()
    assert name == "opencode/a"
    assert adapter.settings().model == "a/one"
    assert adapter.settings().allowed_hosts == {"a.example.com"}
    assert adapter.settings().variant == "low"
    assert oc.settings().model == "b/three"
    chat.screen("provider", "default")
    assert chat.current()[0] == "opencode/b"


async def test_private_inline_menu_without_quiz_admin(chat, tmp_path):
    sender = AsyncMock()
    sender.chat_id = 42
    now = datetime.now(UTC)
    service = bot.Bot(
        sender, bot.BotStore(tmp_path), SnapshotStore(tmp_path), menu=chat, now=lambda: now
    )
    private = {"id": 42, "type": "private"}
    msg = {"chat": private, "from": {"id": 42}, "text": "/provider", "date": int(now.timestamp())}
    sender.updates.return_value = [{"update_id": 1, "message": msg}]
    await service.poll_once(wait=0)
    assert sender.updates.call_args.kwargs["include_callbacks"]
    rows = sender.send.call_args.kwargs["reply_markup"]["inline_keyboard"]
    key = next(row[0]["callback_data"] for row in rows if row[0]["text"] == "codex")
    cb = {"id": "cb", "message": {"chat": private}, "data": key, "from": {"id": 9}}
    sender.updates.return_value = [{"update_id": 2, "callback_query": cb}]
    await service.poll_once(wait=0)
    assert not chat.file.exists()
    sender.updates.return_value = [{"update_id": 3, "callback_query": {**cb, "from": {"id": 42}}}]
    await service.poll_once(wait=0)
    assert chat.load().agent == "codex"
    assert "vencido" in chat.click(key).text
    assert "0/150" in await service.answer("/usage")
    assert service.state.asked == 0
    sender.typing.assert_not_awaited()


async def test_switch_next_question_and_drop_old_context(chat, monkeypatch, tmp_path):
    sender = AsyncMock()
    monkeypatch.setattr(bot, "check_isolation", AsyncMock(return_value=None))
    calls = []

    async def run(self, prompt, **kwargs):
        calls.append((self._adapter.name, prompt))
        return AgentOutput(summary="ok", usage=AgentUsage(input_tokens=8, output_tokens=4))

    monkeypatch.setattr(bot.AgentRunner, "run_local", run)
    service = bot.Bot(sender, bot.BotStore(tmp_path), SnapshotStore(tmp_path), menu=chat)
    await service.answer("/provider codex")
    await service.answer("first question")
    await service.answer("second question")
    ChatMenu(chat.paths).screen("provider", "antigravity")
    await service.answer("third question")
    assert [c[0] for c in calls] == ["codex", "codex", "antigravity"]
    assert "first question" in calls[1][1]
    assert "first question" not in calls[2][1]
    assert "24 de entrada y 12 de salida" in await service.answer("/usage")
    service.state.day -= timedelta(days=1)
    assert "0/150" in await service.answer("/usage")
