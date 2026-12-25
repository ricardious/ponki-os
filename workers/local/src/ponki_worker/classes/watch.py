"""New class recordings on Drive, announced on Telegram with buttons (ADR-0033). No AI here."""

import re
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Course
from ponki_worker.classes.chat import heading, reference
from ponki_worker.classes.drive import DriveFile
from ponki_worker.classes.partial import DriveReader, NoTranscriptError
from ponki_worker.classes.transcript import (
    LOCAL,
    ClassStore,
    Transcript,
    fetch_text,
    is_recording,
    recorded_at,
    repair,
    title_of,
)
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes import NoteCourse, matches_course
from ponki_worker.telegram import Fmt

FIRST_DAYS = timedelta(days=3)  # what the first run announces
RECENT = timedelta(days=14)
MAX_PER_RUN = 6
MAX_TRIES = 3
_SECTION = re.compile(r"secci[oó]n\s+(\S+)", re.I)
_LAB = re.compile(r"^laboratorio\s+", re.I)


class WatchState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    since: AwareDatetime | None = None
    seen: set[str] = set()
    tries: dict[str, int] = {}


class WatchStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "classes" / "watch.json"

    def load(self) -> WatchState:
        try:
            return WatchState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return WatchState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; delete it") from None

    def save(self, state: WatchState) -> None:
        write_private(self.path, state.model_dump_json(indent=2))


@dataclass
class Found:
    ready: list[Transcript] = field(default_factory=list)
    silent: list[DriveFile] = field(default_factory=list)  # Google transcription was off
    failed: list[DriveFile] = field(default_factory=list)


def my_course(title: str, courses: Sequence[Course]) -> Course | None:
    """The active course of a class, and of its section when both names say one."""
    label = _LAB.sub("", title)
    section = _SECTION.search(title)
    for course in courses:
        name = repair(course.name)
        if not matches_course(label, NoteCourse(course.id, name)):
            continue
        own = _SECTION.search(name)
        if not section or not own or section[1].casefold() == own[1].casefold():
            return course
    return None


def is_mine(title: str, courses: Sequence[Course]) -> bool:
    return my_course(title, courses) is not None


def look(
    items: Sequence[DriveFile],
    courses: Sequence[Course],
    state: WatchState,
    store: ClassStore,
    open_reader: Callable[[], AbstractContextManager[DriveReader]],
    now: datetime,
) -> Found:
    """Read each new class once. ``state`` changes in memory: save it after telling the owner."""
    state.since = state.since or now - FIRST_DAYS
    recent = [i for i in items if is_recording(i) and recorded_at(i) >= now - RECENT]
    ids = {i.id for i in recent}
    state.seen &= ids
    state.tries = {k: n for k, n in state.tries.items() if k in ids}
    new = sorted(
        (
            i
            for i in recent
            if i.id not in state.seen
            and recorded_at(i) >= state.since
            and is_mine(title_of(i.name), courses)
        ),
        key=recorded_at,
    )[:MAX_PER_RUN]
    found = Found()
    if not new:
        return found
    with open_reader() as drive:
        for item in new:
            try:
                found.ready.append(fetch_text(drive, store, item))
            except NoTranscriptError:
                found.silent.append(item)
            except ConfigurationError:
                state.tries[item.id] = state.tries.get(item.id, 0) + 1
                if state.tries[item.id] < MAX_TRIES:
                    continue
                found.failed.append(item)
            state.seen.add(item.id)
    return found


def buttons(item: Transcript) -> dict[str, Any]:
    ref = reference(item)

    def button(label: str, action: str) -> dict[str, str]:
        return {"text": label, "callback_data": f"class:{action} {ref}"}

    return {
        "inline_keyboard": [
            [button("🧾 Resumen", "resumen"), button("📓 Apuntes", "apuntes")],
            [button("📅 Buscar fechas", "fechas"), button("📄 Transcripción", "texto")],
        ]
    }


def messages(found: Found, *, auto_notes: bool = False) -> list[tuple[str, dict[str, Any] | None]]:
    fmt = Fmt(html=True)
    result: list[tuple[str, dict[str, Any] | None]] = []
    for item in found.ready:
        minutes = max(c.end for c in item.cues) // 60
        words = sum(len(c.text.split()) for c in item.cues)
        result.append(
            (
                f"🎙 {fmt.b('Clase nueva')}\n{fmt.esc(heading(item))}\n"
                f"{minutes} min · {words} palabras\n"
                + ("Preparo los apuntes para Obsidian.\n" if auto_notes else "")
                + fmt.i(
                    "Resumen, Apuntes y Buscar fechas envían la transcripción a la IA "
                    "y usan tu cuota."
                ),
                buttons(item),
            )
        )
    for items, title in (
        (found.silent, "Grabaciones sin transcripción de Google"),
        (found.failed, "Grabaciones que no pude leer"),
    ):
        if items:
            lines = [
                f"• {recorded_at(i).astimezone(LOCAL):%d/%m %H:%M} · {fmt.esc(title_of(i.name))}"
                for i in items
            ]
            result.append(("\n".join([f"🎞 {fmt.b(title)}", *lines]), None))
    return result
