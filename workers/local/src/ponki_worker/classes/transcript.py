"""Google Meet transcripts, taken from the subtitle track Meet embeds in each recording.

Only the transcript is kept, never the video. Speakers are replaced before anything is saved:
the one who talks most is "Catedrático", the rest "Estudiante N" (ADR-0011: other people's data
is not collected). Names said aloud inside the text cannot all be detected and may remain.
"""

import hashlib
import re
import subprocess
import unicodedata
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, TypeAdapter, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.classes.drive import DriveFile, Rclone
from ponki_worker.classes.partial import (
    DriveReader,
    NoTranscriptError,
    PartialUnavailableError,
    open_drive,
    pieces,
    rebuild,
)
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes.pdf import Document

TEACHER = "Catedrático"
STUDENT = "Estudiante"
SEGMENT_MINUTES = 10
SAME_CLASS = timedelta(minutes=75)  # a live capture and its recording
LOCAL = ZoneInfo("America/Guatemala")  # Meet names recordings in the class' time zone
_CUE = re.compile(
    r"(\d+):(\d\d):(\d\d)[,.]\d+ --> (\d+):(\d\d):(\d\d)[,.]\d+\s*\n(.*?)(?:\n\s*\n|\Z)", re.S
)
_SPEAKER = re.compile(r"^\(([^()\n]{1,80})\)\s*")
# Meet writes dates with a full-width solidus (U+FF0F).
_DATE = re.compile(r"(\d{4})[\uff0f/-](\d{2})[\uff0f/-](\d{2})[ T](\d{2}):(\d{2})")
_PREFIX = re.compile(r"^\d{3,4}\s*-\s*")
_SUFFIX = re.compile(r"\s*-\s*Recording(\.\w+)?$|\.(mp4|mkv|webm)$", re.I)


class Cue(BaseModel):
    start: int  # seconds from the beginning
    end: int
    speaker: str
    text: str


class Transcript(BaseModel):
    drive_id: str
    title: str
    recorded_at: AwareDatetime | None
    cues: list[Cue]

    @property
    def sha256(self) -> str:
        canonical = "\n".join(f"{c.start}|{c.speaker}|{c.text}" for c in self.cues)
        return hashlib.sha256(canonical.encode()).hexdigest()


def is_recording(item: DriveFile) -> bool:
    return item.mime.startswith("video/") and "recording" in item.name.casefold()


def _reread(match: re.Match[str]) -> str:
    raw = bytearray()
    for char in match[0]:
        try:
            raw += char.encode("cp1252")
        except UnicodeEncodeError:
            if ord(char) > 0xFF:
                return match[0]
            raw.append(ord(char))
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return match[0]  # it was right already


def repair(text: str) -> str:
    """Undo the damage of old systems: «SecciÃ³n» is «Sección» and «DISE\\O» is «DISEÑO».

    The second comes from the Spanish 7-bit alphabet, where Ñ takes the place of the backslash.
    """
    text = re.sub(r"[^\x00-\x7f]+", _reread, text)
    return re.sub(r"(?<=[^\W\d_])\\(?=[^\W\d_])", "Ñ", text)


def title_of(name: str) -> str:
    return _SUFFIX.sub("", _PREFIX.sub("", repair(name))).strip()


def recorded_at(item: DriveFile) -> datetime:
    if found := _DATE.search(item.name):
        y, m, d, hh, mm = map(int, found.groups())
        try:
            return datetime(y, m, d, hh, mm, tzinfo=LOCAL)
        except ValueError:
            pass
    return item.modified


def extract_subtitles(video: Path) -> str:
    try:
        # ffmpeg reads a local file we downloaded; output is the first subtitle track.
        done = subprocess.run(  # noqa: S603
            [  # noqa: S607 - system ffmpeg
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(video),
                "-map",
                "0:s:0",
                "-c:s",
                "srt",
                "-f",
                "srt",
                "-",
            ],
            capture_output=True,
            timeout=600,
            check=False,
        )
    except FileNotFoundError:
        raise ConfigurationError("ffmpeg not found; install it") from None
    except subprocess.TimeoutExpired:
        raise ConfigurationError("reading the recording took too long") from None
    if done.returncode != 0 or not done.stdout.strip():
        raise NoTranscriptError
    return done.stdout.decode("utf-8", "replace")


def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    speaker = ""
    for found in _CUE.finditer(text.replace("\r\n", "\n")):
        h1, m1, s1, h2, m2, s2 = map(int, found.groups()[:6])
        body = " ".join(found.group(7).split())
        if who := _SPEAKER.match(body):
            speaker, body = who.group(1).strip(), body[who.end() :]
        if body:
            start, end = h1 * 3600 + m1 * 60 + s1, h2 * 3600 + m2 * 60 + s2
            cues.append(Cue(start=start, end=end, speaker=speaker, text=body))
    return cues


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def anonymize(cues: list[Cue]) -> list[Cue]:
    words = Counter[str]()
    for cue in cues:
        if cue.speaker:  # an unnamed voice, or the chat, is not the teacher
            words[cue.speaker] += len(cue.text.split())
    teacher = words.most_common(1)[0][0] if words else ""
    labels: dict[str, str] = {}
    for cue in cues:
        if cue.speaker not in labels:
            students = sum(1 for label in labels.values() if label != TEACHER)
            labels[cue.speaker] = TEACHER if cue.speaker == teacher else f"{STUDENT} {students + 1}"
    # Full names said aloud, in any letter case or accents.
    names = sorted((n for n in labels if len(n) > 3), key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(_fold(n)) for n in names)) if names else None
    out = []
    for cue in cues:
        text = cue.text
        if pattern and pattern.search(_fold(text)):
            folded = _fold(text)
            if len(folded) == len(text):  # same positions: replace in the original
                for match in reversed(list(pattern.finditer(folded))):
                    original = next(n for n in names if _fold(n) == match.group(0))
                    text = text[: match.start()] + labels[original] + text[match.end() :]
        out.append(cue.model_copy(update={"speaker": labels[cue.speaker], "text": text}))
    return out


def to_document(transcript: Transcript, minutes: int = SEGMENT_MINUTES) -> Document:
    """Stretches of ``minutes``; one line per speaker turn, with its time."""
    pages: dict[int, list[str]] = {}
    turn: tuple[int, str] | None = None
    for cue in transcript.cues:
        index = cue.start // (minutes * 60)
        lines = pages.setdefault(index, [])
        if turn == (index, cue.speaker) and lines:
            lines[-1] += f" {cue.text}"
        else:
            m, s = divmod(cue.start, 60)
            lines.append(f"[{m:02d}:{s:02d}] {cue.speaker}: {cue.text}")
            turn = (index, cue.speaker)
    if not pages:
        raise ConfigurationError("the transcript is empty")
    last = max(c.end for c in transcript.cues)
    indexes = range(max(pages) + 1)
    end = -(-last // 60)  # minutes, rounded up
    labels = tuple(f"{i * minutes}\u2013{min((i + 1) * minutes, end)}" for i in indexes)
    texts = tuple("\n".join(pages.get(i, [])) for i in indexes)
    return Document(f"{transcript.title}.txt", transcript.sha256, texts, labels)


class ClassStore:
    """The last listing and the saved transcripts, under ``data/classes`` (0600)."""

    def __init__(self, data_dir: Path) -> None:
        self.directory = data_dir / "classes"
        self.downloads = self.directory / "downloads"

    def save_listing(self, items: list[DriveFile]) -> None:
        body = "[" + ",".join(i.model_dump_json() for i in items) + "]"
        write_private(self.directory / "listing.json", body)

    def listing(self) -> list[DriveFile]:
        try:
            raw = (self.directory / "listing.json").read_text(encoding="utf-8")
            return TypeAdapter(list[DriveFile]).validate_json(raw)
        except FileNotFoundError:
            raise ConfigurationError("list the classes first: ponki classes list") from None
        except (OSError, ValidationError):
            raise ConfigurationError("the saved class listing is unreadable") from None

    def saved(self) -> list[Transcript]:
        """Local captures and fetched recordings, independent of the Drive listing."""
        result = []
        for path in (self.directory / "transcripts").glob("*.json"):
            if path.is_symlink():
                continue
            try:
                item = self.load(path.stem)
            except ConfigurationError:
                continue
            if item and item.drive_id == path.stem and item.cues:
                result.append(item)
        return sorted(
            result,
            key=lambda t: (
                t.recorded_at.timestamp() if t.recorded_at else float("-inf"),
                t.drive_id,
            ),
            reverse=True,
        )

    def _summary_path(self, item: Transcript) -> Path:
        key = hashlib.sha256(f"{item.drive_id}:{item.sha256}".encode()).hexdigest()
        return self.directory / "summaries" / f"{key}.txt"

    def summary(self, item: Transcript) -> str | None:
        try:
            return self._summary_path(item).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def save_summary(self, item: Transcript, text: str) -> None:
        write_private(self._summary_path(item), text)

    # Notes made without asking: one file per class waiting, and one per class already sent.

    @property
    def auto_notes(self) -> bool:
        return not (self.directory / "manual-notes").exists()

    def set_auto_notes(self, on: bool) -> None:
        mark = self.directory / "manual-notes"
        if on:
            mark.unlink(missing_ok=True)
        else:
            write_private(mark, "")

    def queue_notes(self, item: Transcript) -> None:
        if self.auto_notes and not (self.directory / "notes-done" / item.drive_id).exists():
            write_private(self.directory / "notes-queue" / item.drive_id, "")

    def queued_notes(self) -> list[Transcript]:
        waiting = {p.name for p in (self.directory / "notes-queue").glob("*")}
        return [t for t in reversed(self.saved()) if t.drive_id in waiting] if waiting else []

    def take_notes(self, item: Transcript, course: int) -> bool:
        """Leave the queue. False if this class (live or recorded) already has its notes."""
        (self.directory / "notes-queue" / item.drive_id).unlink(missing_ok=True)
        done = self.directory / "notes-done"
        for path in done.glob("*"):
            other = self.load(path.name)
            if path.name == item.drive_id or (
                path.read_text(encoding="utf-8").strip() == str(course)
                and other
                and other.recorded_at
                and item.recorded_at
                and abs(other.recorded_at - item.recorded_at) < SAME_CLASS
            ):
                return False
        write_private(done / item.drive_id, str(course))
        return True

    def dates_path(self, item: Transcript) -> Path:
        return self._summary_path(item).with_suffix(".dates.json")

    def _path(self, drive_id: str) -> Path:
        if not re.fullmatch(r"[\w-]{10,200}", drive_id):
            raise ConfigurationError("unexpected Drive file id")
        return self.directory / "transcripts" / f"{drive_id}.json"

    def save(self, transcript: Transcript) -> None:
        write_private(self._path(transcript.drive_id), transcript.model_dump_json())

    def load(self, drive_id: str) -> Transcript | None:
        try:
            return Transcript.model_validate_json(self._path(drive_id).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            raise ConfigurationError("a saved transcript is unreadable") from None


def _clean(store: ClassStore) -> None:
    """Leftovers of an interrupted download."""
    if store.downloads.is_dir():
        for old in store.downloads.iterdir():
            if old.is_file():
                old.unlink()


def _keep(store: ClassStore, item: DriveFile, video: Path) -> Transcript:
    """Save the anonymized transcript and delete the file, whatever happens."""
    try:
        cues = parse_srt(extract_subtitles(video))
    finally:
        video.unlink(missing_ok=True)
    if not cues:
        raise ConfigurationError("the recording's transcript is empty")
    transcript = Transcript(
        drive_id=item.id,
        title=title_of(item.name),
        recorded_at=recorded_at(item),
        cues=anonymize(cues),
    )
    store.save(transcript)
    return transcript


def fetch_text(drive: DriveReader, store: ClassStore, item: DriveFile) -> Transcript:
    """Read only the transcript of a recording. The video is never downloaded."""
    if saved := store.load(item.id):
        return saved
    parts = pieces(drive.reader(item), item.size)
    _clean(store)
    store.downloads.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = store.downloads / "transcript.mp4"
    try:
        rebuild(parts, item.size, target)
        return _keep(store, item, target)
    finally:
        target.unlink(missing_ok=True)


def fetch(rclone: Rclone, store: ClassStore, item: DriveFile) -> Transcript:
    """The transcript alone if possible; otherwise download the video, use it and delete it."""
    if saved := store.load(item.id):
        return saved
    try:
        with open_drive(rclone) as drive:
            return fetch_text(drive, store, item)
    except PartialUnavailableError:
        _clean(store)
        return _keep(store, item, rclone.download(item, store.downloads))
