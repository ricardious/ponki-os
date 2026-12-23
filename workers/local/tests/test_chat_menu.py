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


def test_model_pages_keep_native_labels_and_ids(chat, monkeypatch):
    catalog = {f"m-{i}": f"Native {i}" for i in range(25)}
    monkeypatch.setattr(menu, "codex_models", lambda _: catalog)
    chat.screen("provider", "codex")
    page = chat.screen("model")
    for _ in range(2):
        rows = chat.buttons("model", page)
        page = chat.click(rows[-1][-1]["callback_data"])
    rows = chat.buttons("model", page)
    assert rows[0][0]["text"] == "Native 19"
    chat.click(rows[0][0]["callback_data"])
    assert chat.load().model == "m-19"


def test_native_google_names_are_not_limited_to_known_families(chat, monkeypatch):
    monkeypatch.setattr(
        menu, "google_info", lambda *_: "new-v2\tNew (High)\nprivate@example.test\n"
    )
    chat.screen("provider", "antigravity")
    screen = chat.screen("model")
    assert screen.options == ("default", "new-v2")
    assert chat.buttons("model", screen)[1][0]["text"] == "New (High)"


def test_discovered_opencode_model_reuses_only_selected_profile(chat, monkeypatch):
    oc = OpenCodeAdapter(chat.paths)
    oc.save_settings(OpenCodeSettings(model="a/old", allowed_hosts={"a.example.com"}))
    monkeypatch.setattr(menu, "opencode_models", lambda *_: ["a/new"])
    chat.screen("provider", "opencode/a")
    assert "a/new" in chat.screen("model").options
    chat.screen("model", "a/new")
    chat.screen("effort", "high")
    chat.screen("model", "b/new")
    _, adapter = ChatMenu(chat.paths).current()
    assert adapter.settings().model == "a/new"
    assert adapter.settings().allowed_hosts == {"a.example.com"}
    assert adapter.settings().variant == "high"
    assert oc.settings().model == "a/old"


async def test_local_exam_freezes_chat_and_never_uses_openai_key(chat, monkeypatch):
    from ponki_contracts.quizzes import QuizQuestionRecord
    from ponki_worker.agents.base import AgentRunner
    from ponki_worker.integrations.moodle.session import LocalQuizDefaults
    from ponki_worker.quizzes.local_ai import LocalExamPayload, resolve_exam_ai

    chat.screen("provider", "antigravity")
    chat.screen("model", "new-v2")
    chat.screen("effort", "high")
    ai = resolve_exam_ai(chat.paths, LocalQuizDefaults())
    payload = LocalExamPayload(provider=ai.provider, model=ai.model, target="lab", quiz_id="1")
    assert payload.model_dump(mode="json")["provider"] == "antigravity"
    chat.screen("provider", "codex")

    async def run(self, prompt, **kwargs):
        assert self._adapter.name == "antigravity"
        assert self._adapter.model() == "new-v2"
        assert self._adapter._effort == "high"
        return AgentOutput(summary='{"text":"sample"}')

    monkeypatch.setattr(AgentRunner, "run_local", run)
    result = await ai.override.solve(
        QuizQuestionRecord(
            question_id="q", question_key="abcdefgh", question_index=0, question_type="text"
        )
    )
    assert result.text == "sample"
    assert not result.parse_error

    # Verify ChatProvider forwards question images to AgentRunner.run_local
    captured_imgs: list[object] = []

    async def run_with_imgs(self, prompt, **kwargs):
        captured_imgs.append((prompt, kwargs.get("images")))
        return AgentOutput(summary='{"selected":[0]}')

    monkeypatch.setattr(AgentRunner, "run_local", run_with_imgs)
    img_bytes = b"\x89PNG\r\n\x1a\n123456"
    img_res = await ai.override.solve(
        QuizQuestionRecord(
            question_id="q-img",
            question_key="imgkey12",
            question_index=1,
            question_type="single_choice",
            has_images=True,
        ),
        images={"asset_1": (img_bytes, "image/png")},
    )
    assert img_res.selected == [0]
    assert captured_imgs
    assert "/workspace/image_0.png" in captured_imgs[0][0]
    assert captured_imgs[0][1] == [("asset_1.png", img_bytes)]

    assert resolve_exam_ai(chat.paths, LocalQuizDefaults()).provider == "codex"
    independent = resolve_exam_ai(chat.paths, LocalQuizDefaults(follow_chat=False))
    assert independent.override is None
    assert independent.provider == "openai"


def test_legacy_exam_defaults_and_explicit_override(chat):
    from ponki_contracts.quizzes import QuizUserDefaults
    from ponki_worker.integrations.moodle.session import LocalQuizDefaultsStore

    store = LocalQuizDefaultsStore(chat.paths.config_dir)
    store.save(QuizUserDefaults())
    assert store.load().follow_chat
    store.save(QuizUserDefaults(provider="ollama", model="local"))
    assert not store.load().follow_chat
    store.save(store.load().model_copy(update={"follow_chat": True}))
    assert store.load().follow_chat
