import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import (
    DEFAULT_SITE,
    AcademicSession,
    Course,
    SessionStore,
    Snapshot,
    SnapshotStore,
)
from ponki_worker.academic.alerts import (
    MAX_LINES,
    AlertState,
    AlertStore,
    format_changes,
    format_summary,
    reminders,
)
from ponki_worker.academic.sync import Assignment, Event
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError
from ponki_worker.telegram import (
    TelegramConfig,
    TelegramError,
    TelegramSender,
    load_config,
    split,
)

BOT = "123456:" + "A" * 35
MOODLE_TOKEN = "c3" * 16
NOW = datetime.now(UTC).replace(microsecond=0)


def snapshot(**overrides) -> Snapshot:
    tasks = [
        Assignment(id=1, name="Tarea mañana", due=NOW + timedelta(hours=20), status="new"),
        Assignment(id=2, name="Tarea hoy", due=NOW + timedelta(hours=2), status="new"),
        Assignment(id=3, name="Ya entregada", due=NOW + timedelta(hours=2), status="submitted"),
        Assignment(id=4, name="Vencida", due=NOW - timedelta(hours=1), status="new"),
        Assignment(id=5, name="En cinco días", due=NOW + timedelta(days=5), status="draft"),
    ]
    events = [
        Event(id=10, name="Quiz 1 cierra", course="SO2", module="quiz", when=NOW + timedelta(1)),
        Event(id=11, name="Tarea hoy", course="SO2", module="assign", when=NOW + timedelta(1)),
    ]
    values = {
        "taken_at": NOW,
        "courses": [Course(id=7, name="SO2", assignments=tasks)],
        "events": events,
    } | overrides
    return Snapshot(**values)


class FakeServices:
    """Telegram's sendMessage and Moodle's submission status."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.submitted: set[int] = set()
        self.telegram_answer: dict = {"ok": True, "result": {}}
        self.moodle_down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.telegram.org":
            assert request.url.path == f"/bot{BOT}/sendMessage"
            self.sent.append(json.loads(request.content))
            return httpx.Response(200, json=self.telegram_answer)
        assert request.url.host == "uedi.ingenieria.usac.edu.gt"
        if self.moodle_down:
            raise httpx.ConnectError("down")
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert form["wsfunction"] == "mod_assign_get_submission_status"
        status = "submitted" if int(form["assignid"]) in self.submitted else "new"
        return httpx.Response(200, json={"lastattempt": {"submission": {"status": status}}})


@pytest.fixture
def services() -> FakeServices:
    return FakeServices()


def configure(config_dir, mode=0o600):
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "telegram.token").write_text(BOT + "\n")
    (config_dir / "telegram.json").write_text('{"chat_id": 42}')
    for name in ("telegram.token", "telegram.json"):
        (config_dir / name).chmod(mode)


@pytest.fixture
def run(services, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    monkeypatch.setattr(cli, "summary_due", lambda state, now: False)
    monkeypatch.setattr(cli, "plan_due", lambda state, now: False)
    SessionStore(tmp_path / "config").save(
        AcademicSession(site=DEFAULT_SITE, user_id=7, token=MOODLE_TOKEN)
    )
    SnapshotStore(tmp_path / "data").save(snapshot())
    configure(tmp_path / "config")

    def invoke(*args):
        state = cli.CliState(
            transport=httpx.MockTransport(services.handle),
            store=CredentialStore(tmp_path / "config"),
            data_dir=tmp_path / "data",
        )
        argv = ["--api-url", "https://api.test", "academic", *map(str, args)]
        return CliRunner().invoke(cli.app, argv, obj=state)

    invoke.store = AlertStore(tmp_path / "data")
    return invoke


# ---------------------------------------------------------------- Telegram client


def test_split_keeps_everything_under_the_limit():
    text = "\n".join(f"línea {i} " + "x" * 30 for i in range(50)) + "\n" + "y" * 250
    chunks = split(text, limit=100)
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_config_must_be_private(tmp_path):
    assert load_config(tmp_path) is None
    configure(tmp_path, mode=0o644)
    with pytest.raises(ConfigurationError, match="private"):
        load_config(tmp_path)
    configure(tmp_path)
    config = load_config(tmp_path)
    assert config.chat_id == 42
    assert BOT not in repr(config)


async def test_sender_plain_text_to_one_chat(services):
    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT), chat_id=42),
        transport=httpx.MockTransport(services.handle),
    )
    await sender.send("<b>no</b> [formato](http://x)", silent=True)
    (sent,) = services.sent
    assert sent["chat_id"] == 42
    assert sent["text"] == "<b>no</b> [formato](http://x)"
    assert "parse_mode" not in sent
    assert sent["disable_notification"] is True
    assert sent["link_preview_options"] == {"is_disabled": True}


async def test_sender_errors_never_show_the_token(services):
    def down(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    config = TelegramConfig(token=SecretStr(BOT), chat_id=42)
    with pytest.raises(TelegramError) as caught:
        await TelegramSender(config, transport=httpx.MockTransport(down)).send("hola")
    assert BOT not in str(caught.value)
    services.telegram_answer = {"ok": False, "description": "Forbidden: bot was blocked"}
    with pytest.raises(TelegramError, match="blocked") as caught:
        await TelegramSender(config, transport=httpx.MockTransport(services.handle)).send("x")
    assert BOT not in str(caught.value)


# ---------------------------------------------------------------- what is due


def test_reminder_windows():
    due = dict(reminders(snapshot(), AlertState(), NOW))
    names = {item.name: key.rsplit(":", 1)[1] for key, item in due.items()}
    assert names == {"Tarea mañana": "24 h", "Tarea hoy": "3 h", "Quiz 1 cierra": "24 h"}
    later = snapshot(events=[])
    keys = [k for k, _ in reminders(later, AlertState(reminded=dict.fromkeys(due, NOW)), NOW)]
    assert keys == []
    # Twenty hours later the first one enters its 3 h window: one more reminder.
    keys = [
        k
        for k, _ in reminders(
            later, AlertState(reminded=dict.fromkeys(due, NOW)), NOW + timedelta(hours=18)
        )
    ]
    assert keys == [f"assign:1:{int((NOW + timedelta(hours=20)).timestamp())}:3 h"]


def test_changed_due_date_reminds_again():
    first = dict(reminders(snapshot(events=[]), AlertState(), NOW))
    moved = snapshot(events=[])
    moved.courses[0].assignments[1].due = NOW + timedelta(hours=1)
    again = dict(reminders(moved, AlertState(reminded=dict.fromkeys(first, NOW)), NOW))
    assert [item.name for item in again.values()] == ["Tarea hoy"]


def test_other_activities_are_reminded():
    quiz = Event(id=10, name="Quiz", course="SO2", module="quiz", when=NOW + timedelta(hours=5))
    due = reminders(snapshot(courses=[], events=[quiz]), AlertState(), NOW)
    assert [(item.kind, item.name) for _, item in due] == [("quiz", "Quiz")]


def test_summary_and_limits():
    text = format_summary(snapshot(), NOW)
    assert "Tarea mañana" in text
    assert "En cinco días" in text
    assert "Quiz 1 cierra (cuestionario)" in text
    assert "Ya entregada" not in text
    assert "Vencida" not in text
    assert "datos de hace" not in text
    old = format_summary(snapshot(taken_at=NOW - timedelta(hours=20)), NOW)
    assert "datos de hace 20 h" in old
    assert "Nada pendiente" in format_summary(snapshot(courses=[], events=[]), NOW)
    many = format_changes([f"cambio {i}" for i in range(MAX_LINES + 5)], [])
    assert many.count("•") == MAX_LINES
    assert "y 5 más" in many
    assert format_changes([], []) is None


# ---------------------------------------------------------------- commands


def test_alerts_dry_run_sends_and_records_nothing(run, services):
    result = run("alerts", "--dry-run", "--summary")
    assert "Vence pronto" in result.output
    assert "Próximos 7 días" in result.output
    assert services.sent == []
    assert not run.store.path.exists()


def test_alerts_once_and_only_while_pending(run, services):
    services.submitted = {1}  # submitted after the last synchronization
    result = run("alerts")
    assert result.exit_code == 0, result.output
    (message,) = services.sent
    assert "Tarea hoy" in message["text"]
    assert "Tarea mañana" not in message["text"]
    assert "Quiz 1 cierra" in message["text"]
    assert len(run.store.load().reminded) == 3  # the submitted one is settled too
    assert run.store.path.stat().st_mode & 0o077 == 0
    run("alerts")
    assert len(services.sent) == 1


def test_alerts_without_moodle_still_remind(run, services):
    services.moodle_down = True
    run("alerts")
    (message,) = services.sent
    assert "no pude confirmar" in message["text"]


def test_alerts_summary_once_a_day(run, services, monkeypatch):
    monkeypatch.setattr(cli, "summary_due", lambda state, now: state.summary_day is None)
    run("alerts")
    assert [m["text"].split("\n")[0] for m in services.sent] == [
        "⏰ Vence pronto",
        "☀️ Próximos 7 días",
    ]
    run("alerts")
    assert len(services.sent) == 2


def test_alerts_failed_send_records_nothing(run, services):
    services.telegram_answer = {"ok": False, "description": "chat not found"}
    result = run("alerts")
    assert result.exit_code == 1
    assert "chat not found" in result.output
    assert not run.store.path.exists()


def test_sync_notify_sends_changes(run, services, monkeypatch):
    async def fake_sync(client, user_id, old, **kwargs):
        new = old.model_copy(deep=True)
        new.courses[0].assignments.append(Assignment(id=99, name="Pr-2.1"))
        return new

    monkeypatch.setattr(cli, "synchronize", fake_sync)
    result = run("sync", "--notify")
    assert "Changes sent to Telegram" in result.output
    (message,) = services.sent
    assert "SO2: new assignment Pr-2.1" in message["text"]
    run("sync", "--notify")  # nothing changed: nothing sent
    assert len(services.sent) == 1


def test_sync_notify_failure_keeps_the_snapshot(run, services, monkeypatch, tmp_path):
    async def fake_sync(client, user_id, old, **kwargs):
        new = old.model_copy(deep=True)
        new.courses[0].assignments.append(Assignment(id=99, name="Pr-2.1"))
        return new

    monkeypatch.setattr(cli, "synchronize", fake_sync)
    (tmp_path / "config" / "telegram.json").unlink()
    result = run("sync", "--notify")
    assert result.exit_code == 0
    assert "not configured" in result.output
    saved = SnapshotStore(tmp_path / "data").load()
    assert any(a.id == 99 for a in saved.courses[0].assignments)
