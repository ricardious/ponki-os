import asyncio
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from ponki_worker.academic.sync import Course
from ponki_worker.classes.attend import supervise, wait_for_start
from ponki_worker.classes.live import LiveClass, LiveReporter, Receiver, follow
from ponki_worker.classes.schedule import ScheduleStore, Slot, command, parse, skip
from ponki_worker.classes.transcript import ClassStore, Cue, Transcript

GT = ZoneInfo("America/Guatemala")
MONDAY = date(2026, 12, 14)
LINK = "https://meet.google.com/abc-defg-hij"
COURSES = [Course(id=7, name="SO2 Sección A")]
TOKEN = "t" * 43


def at(hour, minute=0, day=MONDAY):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=GT)


def add(store, text=f"/horario 7 lun mié 07:10-08:50 {LINK}"):
    return command(store, COURSES, text, html=False).text


def test_schedule_from_a_message(tmp_path):
    store = ScheduleStore(tmp_path)
    assert "Aún no hay clases" in command(store, COURSES, "/horario", html=False).text
    assert "SO2 Sección A · lun mie 07:10-08:50" in add(store)
    slot = store.load().slots[0]
    assert (slot.code, slot.days, slot.link) == ("abc-defg-hij", [0, 2], LINK)
    assert store.path.stat().st_mode & 0o077 == 0
    assert "1. SO2" in command(store, COURSES, "/horario", html=False).text
    assert "quité" in command(store, COURSES, "/horario quitar 1", html=False).text
    assert store.load().slots == []


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (f"99 lun 07:00-08:00 {LINK}", "curso"),
        ("7 lun 07:00-08:00 https://evil.example/abc-defg-hij", "enlace"),
        ("7 lun 07:00-08:00 https://meet.google.com.evil.example/abc-defg-hij", "enlace"),
        (f"7 lun {LINK}", "horas"),
        (f"7 lun 25:00-26:00 {LINK}", "24 horas"),
        (f"7 lun 09:00-08:00 {LINK}", "terminar"),
        (f"7 07:00-08:00 {LINK}", "días"),
        (f"7 lunes xyz 07:00-08:00 {LINK}", "días"),
    ],
)
def test_wrong_messages_are_explained(text, problem):
    answer = parse(text, COURSES)
    assert isinstance(answer, str)
    assert problem in answer


def test_the_google_account_can_be_chosen():
    slot = parse(f"7 lun 07:00-08:00 {LINK}?authuser=1", COURSES)
    assert isinstance(slot, Slot)
    assert slot.link == f"{LINK}?authuser=1"


def test_due_only_at_its_time_and_once(tmp_path):
    store = ScheduleStore(tmp_path)
    add(store)
    schedule = store.load()
    assert schedule.due(at(7, 0)) is None
    assert schedule.due(at(7, 5)) is not None
    assert schedule.due(at(8, 49)) is not None
    assert schedule.due(at(8, 50)) is None
    assert schedule.due(at(7, 5, MONDAY + timedelta(days=1))) is None
    store.mark(1, done=MONDAY)
    assert store.load().due(at(8)) is None
    assert store.load().due(at(8, 0, MONDAY + timedelta(days=7))) is not None


def test_skip_button_only_for_today(tmp_path):
    store = ScheduleStore(tmp_path)
    add(store)
    today = datetime.now(GT).date()
    assert "otro día" in skip(store, "attend:skip 1 20200101")
    assert "ya no es válido" in skip(store, "attend:skip x")
    assert not store.skipped(1, today)
    assert "no entro" in skip(store, f"attend:skip 1 {today:%Y%m%d}")
    assert store.skipped(1, today)


async def test_saying_no_before_the_class(tmp_path):
    store = ScheduleStore(tmp_path)
    add(store)
    slot, sent = store.load().slots[0], []

    async def send(text, markup):
        sent.append((text, markup))
        store.mark(1, skipped=MONDAY)

    assert not await wait_for_start(slot, MONDAY, store, send, lambda: at(7, 5), tick=0.01)
    assert "micrófono y cámara apagados" in sent[0][0]
    assert "skip 1 20261214" in json.dumps(sent[0][1])


async def attend(tmp_path, presences, clock, *, opened=True):
    store = ScheduleStore(tmp_path)
    add(store)
    receiver = Receiver(LiveClass(), TOKEN, join="abc-defg-hij")
    sent, stop, links = [], asyncio.Event(), []

    async def send(text, markup):
        sent.append(text)

    def now():
        receiver.presence = presences.pop(0) if presences else receiver.presence
        return clock.pop(0) if len(clock) > 1 else clock[0]

    def open_link(link):
        links.append(link)
        return opened

    await asyncio.wait_for(
        supervise(store.load().slots[0], MONDAY, store, receiver, send, stop, open_link, now,
                  tick=0.001), 2,
    )  # fmt: skip
    assert links == [LINK]
    return sent


async def test_reports_entering_and_stops_at_the_end(tmp_path):
    clock = [at(7, 9), at(7, 10), at(7, 11), at(7, 12), at(9, 1)]
    sent = await attend(tmp_path, ["", "lobby", "waiting", "captions"], clock)
    assert len(sent) == 1
    assert "Ya estoy dentro" in sent[0]


@pytest.mark.parametrize(("presence", "reason"), [("blocked", "no entré"), ("", "extensión")])
async def test_trouble_is_reported_once(tmp_path, presence, reason):
    sent = await attend(tmp_path, [presence], [at(7, 9), at(7, 20), at(7, 20), at(7, 30), at(9, 1)])
    assert len(sent) == 1
    assert reason in sent[0]


async def test_no_browser(tmp_path):
    sent = await attend(tmp_path, [], [at(7, 9), at(7, 30), at(9, 1)], opened=False)
    assert len(sent) == 1
    assert "navegador" in sent[0]


async def test_the_extension_learns_when_to_enter_and_leave(unused_tcp_port):
    live = LiveClass()

    async def send(text):
        raise AssertionError(text)

    receiver = Receiver(live, TOKEN, unused_tcp_port, join="abc-defg-hij")
    stop = asyncio.Event()
    task = asyncio.create_task(
        follow(LiveReporter(live, "SO2", send, None), receiver, idle_seconds=60, stop=stop,
               tick=0.01)
    )  # fmt: skip
    await asyncio.sleep(0.05)
    url = f"http://127.0.0.1:{unused_tcp_port}/session"
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {TOKEN}"}) as client:

        async def say(status, meeting="abc-defg-hij"):
            return await client.post(url, json={"meeting": meeting, "status": status})

        assert (await say("captions")).json() == {"join": "abc-defg-hij", "leave": False}
        await say("left", "zzz-zzzz-zzz")  # another tab does not count
        assert receiver.presence == "captions"
        assert (await say("hacked")).status_code == 400
        assert (await client.post(url, headers={"Authorization": "x"}, json={})).status_code == 401
        stop.set()
        await asyncio.sleep(0.05)
        assert (await say("captions")).json()["leave"] is True
        await say("left")
    await asyncio.wait_for(task, 3)


def lesson(ref, when):
    cues = [Cue(start=0, end=9, speaker="Catedrático", text="Paginación")]
    return Transcript(drive_id=ref, title="SO2", recorded_at=when, cues=cues)


def test_a_class_gets_notes_once_even_if_heard_twice(tmp_path):
    store = ClassStore(tmp_path)
    live, recorded = lesson("live-20261214-0710", at(7, 10)), lesson("drive-file-0001", at(7, 15))
    other = lesson("drive-file-0002", at(9))
    for item in (live, recorded, other):
        store.save(item)
        store.queue_notes(item)
    assert [t.drive_id for t in store.queued_notes()] == [
        live.drive_id,
        recorded.drive_id,
        other.drive_id,
    ]
    assert store.take_notes(live, 7)
    assert not store.take_notes(recorded, 7)
    assert store.take_notes(other, 7)
    assert store.queued_notes() == []
    store.queue_notes(live)
    assert store.queued_notes() == []
    store.set_auto_notes(False)
    store.queue_notes(lesson("drive-file-0003", at(12)))
    assert store.queued_notes() == []


def test_nothing_happens_outside_class_hours(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from ponki_worker.cli import app

    monkeypatch.setenv("PONKI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PONKI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("ponki_worker.cli.webbrowser.open", lambda _: pytest.fail("opened"))
    result = CliRunner().invoke(app, ["classes", "attend"])
    assert result.exit_code == 0, result.output
    assert "No class now" in result.output


def test_trying_a_meeting_keeps_and_sends_nothing(tmp_path, monkeypatch, unused_tcp_port):
    from typer.testing import CliRunner

    from ponki_worker.cli import app

    monkeypatch.setenv("PONKI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PONKI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("ponki_worker.classes.attend.GRACE", timedelta(minutes=-60))
    opened = []
    monkeypatch.setattr("ponki_worker.cli.webbrowser.open", lambda x: opened.append(x) or True)
    port = str(unused_tcp_port)
    result = CliRunner().invoke(app, ["classes", "attend", "--test", LINK, "--port", port])
    assert result.exit_code == 0, result.output
    assert opened == [LINK]
    assert "nothing was saved" in result.output
    assert not (tmp_path / "data" / "classes").exists()
    wrong = CliRunner().invoke(app, ["classes", "attend", "--test", "https://evil.example"])
    assert wrong.exit_code == 1
