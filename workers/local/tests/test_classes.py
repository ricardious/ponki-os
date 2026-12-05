import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

# Test-only subprocesses with fixed arguments.
# ruff: noqa: S603, S607
from ponki_worker.classes.drive import DriveFile, Rclone
from ponki_worker.classes.transcript import (
    TEACHER,
    ClassStore,
    Transcript,
    anonymize,
    fetch,
    is_recording,
    parse_srt,
    recorded_at,
    title_of,
    to_document,
)
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes.draft import build_prompt

SRT = """1\r
00:00:12,000 --> 00:00:15,000\r
(ANA PÉREZ LÓPEZ) Buenos días, hoy vemos paginación\r
\r
2
00:00:16,000 --> 00:00:19,000
de dos niveles con una tabla externa y otra interna.

3
00:10:05,000 --> 00:10:08,000
(JUAN GÓMEZ) ¿Entra en el parcial?

4
00:10:09,000 --> 00:10:14,000
(ANA PÉREZ LÓPEZ) Sí, Juan Gómez, entra. Como dijo juan gomez, el desplazamiento
"""
NAME = (
    "0285 - CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A - "
    "2026\uff0f12\uff0f03 08:50 CST - Recording"
)


def item(name=NAME, mime="video/mp4", size=100, drive_id="abcDEF1234567890xyz") -> DriveFile:
    return DriveFile(
        id=drive_id, name=name, mime=mime, size=size, modified=datetime(2026, 12, 3, tzinfo=UTC)
    )


def test_parse_keeps_the_speaker_of_continuations():
    cues = parse_srt(SRT)
    assert [(c.start, c.speaker) for c in cues] == [
        (12, "ANA PÉREZ LÓPEZ"),
        (16, "ANA PÉREZ LÓPEZ"),
        (605, "JUAN GÓMEZ"),
        (609, "ANA PÉREZ LÓPEZ"),
    ]
    assert cues[1].text.startswith("de dos niveles")


def test_anonymize_hides_names_also_said_aloud():
    cues = anonymize(parse_srt(SRT))
    assert {c.speaker for c in cues} == {TEACHER, "Estudiante 1"}
    text = " ".join(c.text for c in cues)
    assert "Juan" not in text
    assert "juan" not in text
    assert text.count("Estudiante 1") == 2
    assert "ANA" not in json.dumps([c.model_dump() for c in cues])


def test_document_in_stretches_of_minutes():
    transcript = Transcript(
        drive_id="x" * 20, title="Clase", recorded_at=None, cues=anonymize(parse_srt(SRT))
    )
    document = to_document(transcript)
    assert document.labels == ("0\u201310", "10\u201311")
    assert document.pages[0].startswith("[00:12] Catedrático: Buenos días")
    assert "\n" not in document.pages[0]  # one turn: the two cues are joined
    assert document.has_quote(1, "hoy vemos paginación de dos niveles con una tabla externa")
    assert document.where(2) == "min 10\u201311"
    prompt = build_prompt(document, "SO2", [])
    assert "=== PAGE 2 (minutos 10\u201311) ===" in prompt
    assert "transcripción automática de una clase" in prompt
    assert "CLASE (Clase.txt)" in prompt


def test_names_and_dates():
    assert is_recording(item())
    assert not is_recording(item(name=NAME.replace("Recording", "Chat"), mime="text/plain"))
    assert title_of(NAME) == (
        "CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A - 2026\uff0f12\uff0f03 08:50 CST"
    )
    when = recorded_at(item())
    assert (when.year, when.month, when.day, when.hour, when.minute) == (2026, 12, 3, 8, 50)
    old = "0200 - CLASE MAGISTRAL FISICA BASICA - Sección N2 (2026-04-20 15:35 GMT-6) - Recording"
    assert recorded_at(item(name=old)).day == 20
    assert recorded_at(item(name="sin fecha - Recording.mp4")) == datetime(2026, 12, 3, tzinfo=UTC)


def write_config(path: Path, scope="drive.readonly", mode=0o600) -> None:
    path.write_text(f"[usac]\ntype = drive\nscope = {scope}\ntoken = {{}}\n")
    path.chmod(mode)


def test_rclone_config_must_be_private_and_read_only(tmp_path):
    rclone = Rclone(tmp_path / "rclone.conf")
    with pytest.raises(ConfigurationError, match="rclone config create"):
        rclone.check()
    write_config(rclone.config, mode=0o644)
    with pytest.raises(ConfigurationError, match="private"):
        rclone.check()
    write_config(rclone.config, scope="drive")
    with pytest.raises(ConfigurationError, match=r"drive\.readonly"):
        rclone.check()
    write_config(rclone.config)
    rclone.check()


def fake_rclone(tmp_path: Path, video: Path | None, *, blocked=False) -> Rclone:
    """A stand-in binary: lists one recording and 'downloads' a local file."""
    listing = [
        {
            "ID": "abcDEF1234567890xyz",
            "Name": NAME,
            "MimeType": "video/mp4",
            "Size": 100,
            "ModTime": "2026-12-03T15:00:00Z",
        },
        {
            "ID": "chat1234567890abcdef",
            "Name": NAME.replace("Recording", "Chat"),
            "MimeType": "text/plain",
            "Size": 10,
            "ModTime": "2026-12-03T15:00:00Z",
        },
    ]
    script = tmp_path / "rclone"
    copy = (
        'echo "googleapi: Error 403: cannotDownloadFile" >&2; exit 1'
        if blocked
        else f'cp "{video}" "$5/{NAME}.mp4"'
    )
    script.write_text(
        "#!/bin/sh\n"
        f"case \"$1\" in\n  lsjson) cat <<'EOF'\n{json.dumps(listing)}\nEOF\n;;\n"
        f"  backend) {copy} ;;\nesac\n"
    )
    script.chmod(0o700)
    config = tmp_path / "rclone.conf"
    write_config(config)
    return Rclone(config, binary=str(script))


def test_listing_through_rclone(tmp_path):
    files = fake_rclone(tmp_path, None).shared()
    assert [f.name.endswith("Recording") for f in files] == [True, False]


def test_downloads_disabled_by_the_owner_are_respected(tmp_path):
    rclone = fake_rclone(tmp_path, None, blocked=True)
    with pytest.raises(ConfigurationError, match="disabled downloads"):
        fetch(rclone, ClassStore(tmp_path / "data"), item())


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_fetch_keeps_only_the_anonymized_transcript(tmp_path):
    srt = tmp_path / "subs.srt"
    srt.write_text(SRT, encoding="utf-8")
    video = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=1",
            "-i",
            str(srt),
            "-c:a",
            "aac",
            "-c:s",
            "mov_text",
            "-metadata:s:s:0",
            "language=spa",
            str(video),
        ],
        check=True,
    )
    store = ClassStore(tmp_path / "data")
    transcript = fetch(fake_rclone(tmp_path, video), store, item())
    assert transcript.cues[0].speaker == TEACHER
    assert list(store.downloads.iterdir()) == []  # the video is gone
    saved = store.directory / "transcripts" / "abcDEF1234567890xyz.json"
    assert saved.stat().st_mode & 0o077 == 0
    assert "ANA" not in saved.read_text()
    assert "JUAN" not in saved.read_text()
    assert store.load("abcDEF1234567890xyz") == transcript


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_recording_without_transcript(tmp_path):
    video = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono:d=1",
            "-c:a",
            "aac",
            str(video),
        ],
        check=True,
    )
    with pytest.raises(ConfigurationError, match="no Google transcript"):
        fetch(fake_rclone(tmp_path, video), ClassStore(tmp_path / "data"), item())
