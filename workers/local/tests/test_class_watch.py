import json
import shutil
import struct
import subprocess
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from typer.testing import CliRunner

from ponki_worker.academic.sync import Course
from ponki_worker.classes.drive import DriveFile
from ponki_worker.classes.partial import (
    DriveReader,
    NoTranscriptError,
    PartialUnavailableError,
    pieces,
    rebuild,
)
from ponki_worker.classes.transcript import ClassStore, Cue, Transcript, extract_subtitles
from ponki_worker.classes.watch import WatchState, WatchStore, is_mine, look, messages
from ponki_worker.errors import ConfigurationError

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
NOW = datetime(2026, 12, 15, 18, tzinfo=UTC)
SRT = """1
00:00:12,000 --> 00:00:15,000
(ANA PÉREZ) Buenos días, hoy vemos paginación

2
00:10:05,000 --> 00:10:08,000
(JUAN GÓMEZ) ¿Entra en el parcial?
"""
COURSES = [Course(id=7, name="SISTEMAS OPERATIVOS 2 Sección A")]


def recording(number=1, *, title="CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A", days=0):
    when = NOW - timedelta(days=days)
    return DriveFile(
        id=f"drive-file-{number:04d}",
        name=f"0285 - {title} - {when:%Y\uff0f%m\uff0f%d %H:%M} CST - Recording",
        mime="video/mp4",
        size=1000,
        modified=when,
    )


@pytest.fixture
def make_video(tmp_path):
    def make(*, subtitles: bool):
        srt, video = tmp_path / "s.srt", tmp_path / f"v{subtitles}.mp4"
        srt.write_text(SRT, encoding="utf-8")
        extra = ["-i", str(srt), "-c:s", "mov_text"] if subtitles else []
        noise = ["-f", "lavfi", "-i", "anoisesrc=r=44100:d=620"]
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-v", "error", *noise, *extra, "-c:a", "aac", "-b:a", "128k", str(video)],  # noqa: S607
            check=True,
        )
        return video

    return make


@needs_ffmpeg
def test_transcript_is_the_same_without_reading_the_video(make_video, tmp_path):
    video = make_video(subtitles=True)
    data, read = video.read_bytes(), []

    def part(offset, length):
        read.append(length)
        return data[offset : offset + length]

    copy = tmp_path / "copy.mp4"
    rebuild(pieces(part, len(data)), len(data), copy)
    assert extract_subtitles(copy) == extract_subtitles(video)
    assert sum(read) < len(data) / 10
    assert copy.stat().st_mode & 0o077 == 0


@needs_ffmpeg
def test_the_index_alone_tells_there_is_no_transcript(make_video):
    data = make_video(subtitles=False).read_bytes()
    with pytest.raises(NoTranscriptError):
        pieces(lambda o, n: data[o : o + n], len(data))


@pytest.mark.parametrize(
    "data",
    [
        b"not a video at all, only text" * 4,
        struct.pack(">I4s", 24, b"moov") + struct.pack(">I4s", 900, b"trak") + bytes(8),
        struct.pack(">I4s", 1 << 31, b"moov") + bytes(40),
        struct.pack(">I4s", 0, b"mdat") + bytes(40),
    ],
)
def test_damaged_files_are_refused(data):
    with pytest.raises(ConfigurationError):
        pieces(lambda o, n: data[o : o + n], len(data))


@pytest.mark.parametrize(
    ("status", "total", "body"), [(200, 1000, b"abcd"), (206, 999, b"abcd"), (206, 1000, b"ab")]
)
def test_answers_that_are_not_the_requested_part(status, total, body):
    def answer(request):
        assert request.headers["range"] == "bytes=4-7"
        return httpx.Response(status, content=body, headers={"content-range": f"bytes 4-7/{total}"})

    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://drive")
    with pytest.raises(PartialUnavailableError):
        DriveReader(client).reader(recording())(4, 4)


def test_only_active_courses_and_their_section():
    assert is_mine("CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A", COURSES)
    assert is_mine("LABORATORIO SISTEMAS OPERATIVOS 2 - Sección A", COURSES)
    assert not is_mine("CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección B", COURSES)
    assert not is_mine("CLASE MAGISTRAL FISICA BASICA - Sección A", COURSES)


@pytest.fixture
def run_look(monkeypatch, tmp_path):
    store, state, outcome, asked = ClassStore(tmp_path), WatchState(), {}, []

    def read(_drive, _store, item):
        asked.append(item.id)
        if error := outcome.get(item.id):
            raise error
        cues = [Cue(start=65, end=76, speaker="Catedrático", text="Paginación")]
        return Transcript(drive_id=item.id, title="SO2", recorded_at=NOW, cues=cues)

    monkeypatch.setattr("ponki_worker.classes.watch.fetch_text", read)

    def run(*items, now=NOW):
        return look(items, COURSES, state, store, lambda: nullcontext(None), now)

    return run, state, outcome, asked


def test_each_class_is_announced_once(run_look):
    run, _, outcome, asked = run_look
    other = recording(9, title="CLASE MAGISTRAL FISICA BASICA - Sección A")
    outcome[recording(2).id] = NoTranscriptError()
    found = run(recording(1), recording(2), recording(3, days=6), other)
    assert [t.drive_id for t in found.ready] == [recording(1).id]
    assert [i.id for i in found.silent] == [recording(2).id]
    (text, markup), (silent, none) = messages(found)
    assert "usan tu cuota" in text
    assert "sin transcripción" in silent
    assert none is None
    data = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
    assert all(len(d) <= 64 for d in data)
    assert messages(run(recording(1), recording(2))) == []
    assert len(asked) == 2


def test_a_failed_read_is_retried_then_reported(run_look):
    run, state, outcome, asked = run_look
    outcome[recording(1).id] = PartialUnavailableError("x")
    assert messages(run(recording(1))) == []
    assert messages(run(recording(1))) == []
    assert "no pude leer" in messages(run(recording(1)))[0][0]
    assert messages(run(recording(1))) == []
    assert len(asked) == 3
    run(now=NOW + timedelta(days=30))
    assert not state.seen  # old ids are not kept forever


def test_state_is_private_and_tolerates_newer_fields(tmp_path):
    store = WatchStore(tmp_path)
    store.save(WatchState(seen={"a"}))
    assert store.path.stat().st_mode & 0o077 == 0
    store.path.write_text(json.dumps({"seen": ["a"], "future": 1}))
    assert store.load().seen == {"a"}


def test_watch_without_drive_does_nothing(tmp_path, monkeypatch):
    from ponki_worker.cli import app

    monkeypatch.setenv("PONKI_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("PONKI_DATA_DIR", str(tmp_path / "data"))
    result = CliRunner().invoke(app, ["classes", "watch"])
    assert result.exit_code == 0, result.output
    assert "not configured" in result.output
