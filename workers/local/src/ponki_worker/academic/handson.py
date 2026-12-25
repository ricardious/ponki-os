"""Assignments only the owner can finish: a repository, screenshots, a video, a running project.

PonkiOS writes documents. It must say early when that is not enough, and insist until Moodle
shows the submission. A wrong guess only costs some extra reminders, so plain patterns are fine.
"""

import hashlib
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from ponki_worker.academic.alerts import HANDS_ON_WINDOWS, fold_ascii, when_text
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Assignment, Snapshot
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.telegram import Fmt, clean_course_name

MAX_READS = 5  # per run; the timer fires every 30 minutes
MIN_WORDS = 8
UNREAD = "leer la consigna: no tiene texto suficiente o no pude abrir un adjunto"
MARKED = "la marcaste tú"
COMMANDS = {"/alertas", "/alertar", "/silenciar", "/partes"}
DOCUMENT = "el documento (puedo prepararlo)"
SUBMIT = "solo entregarla en UEDi"
MAX_PARTS = 12
MAX_PART_CHARS = 80

_GAP = r"\W+(?:\w+\W+){0,5}?"
_PATTERNS = {
    "un repositorio": rf"\b(?:enlace|link|url|sub[ei]\w*|crea\w*|publi\w+|entreg\w+|agreg\w+){_GAP}"
    r"repositorio\b|\brepositorio\W+(?:\w+\W+){0,2}?(?:publico|privado|git\w*)\b",
    "capturas de pantalla": r"\bcapturas\b|\bcaptura de (?:la )?pantalla\b|\bpantallazos?\b"
    r"|\bscreenshots?\b",
    "un video": rf"\b(?:grab\w+|enlace|link|sub[ei]\w*|entreg\w+|adjunt\w+){_GAP}video\b"
    r"|\bvideo\W+(?:demostrativo|explicativo|de (?:maximo|minimo|\d+))\b",
    "un proyecto que funcione": r"\bdotnet new\b|\bnpm (?:create|init)\b|\bpacket tracer\b"
    r"|\b(?:aplicacion|proyecto|programa|sistema|api) funcional\b|\bmaquina virtual\b"
    r"|\b(?:implement|desarroll|program|despleg|despliegu)\w*\W+(?:\w+\W+){0,3}?"
    r"(?:aplicacion|api|proyecto|sistema web|sitio web|hu-?\d+)\b",
    "presentarla en persona": r"\b(?:calificacion|entrega|presentacion|exposicion) "
    r"(?:presencial|oral)\b|\bpresencialmente\b|\bdefensa del proyecto\b",
    "hacerla a mano": r"\b(?:hech|escrit|resuelt|resolver|elaborad)\w* a mano\b"
    r"|\bmanuscrit\w+\b",
}
_NEEDS = {label: re.compile(pattern) for label, pattern in _PATTERNS.items()}


_DOCUMENT = re.compile(r"\b(?:pdf|informe|documento|reporte|ensayo)\b")


def needs(text: str) -> list[str]:
    """What the brief asks for that a generated document cannot provide."""
    folded = " ".join(fold_ascii(text).split())
    return [label for label, pattern in _NEEDS.items() if pattern.search(folded)]


class Watch(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    digest: str
    needs: list[str] = []
    silenced: bool = False
    document: bool = False  # the brief also asks for a file PonkiOS can write
    own: list[str] = []  # parts the owner added
    done: list[str] = []

    def parts(self) -> list[str]:
        """What has to be delivered, in a stable order: the number of each part is its place."""
        found = [n for n in self.needs if n not in (MARKED, UNREAD)]
        return [*found, *([DOCUMENT] if self.document and found else []), *self.own]

    def missing(self) -> list[str]:
        parts = self.parts()
        if not parts:
            return self.needs
        return [p for p in parts if p not in self.done] or [SUBMIT]


class HandsOnState(BaseModel):
    watches: dict[int, Watch] = {}

    def active(self) -> dict[int, list[str]]:
        return {i: w.missing() for i, w in self.watches.items() if w.needs and not w.silenced}


class HandsOnStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "academic" / "hands_on.json"

    def load(self) -> HandsOnState:
        try:
            return HandsOnState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return HandsOnState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; delete it") from None

    def save(self, state: HandsOnState) -> None:
        write_private(self.path, state.model_dump_json(indent=2))


def _open_tasks(snapshot: Snapshot, now: datetime) -> list[tuple[int, str, Assignment]]:
    found = [
        (course.id, course.name, task)
        for course in snapshot.courses
        for task in course.assignments
        if task.due and task.due > now and task.status != "submitted"
    ]
    return sorted(found, key=lambda item: item[2].due or now)


def _digest(task: Assignment) -> str:
    return hashlib.sha256(f"{task.name}\n{task.description}".encode()).hexdigest()[:16]


# (course, assignment) -> (text of the brief and its files, whether everything was readable)
ReadBrief = Callable[[int, int], Awaitable[tuple[str, bool]]]


async def scan(
    snapshot: Snapshot, state: HandsOnState, now: datetime, read: ReadBrief
) -> dict[int, Watch]:
    """Read each new or changed brief once, soonest first. A failed read is tried again later."""
    fresh: dict[int, Watch] = {}
    tasks = [
        (course_id, task)
        for course_id, _, task in _open_tasks(snapshot, now)
        if (old := state.watches.get(task.id)) is None or old.digest != _digest(task)
    ]
    for course_id, task in tasks[:MAX_READS]:
        try:
            text, readable = await read(course_id, task.id)
        except (PonkiError, KeyError, TypeError, ValueError, AttributeError):
            continue  # one odd assignment must not stop every other reminder
        brief = f"{task.name}\n{task.description}\n{text}"
        found = needs(brief)
        if not found and (not readable or len(re.findall(r"\w+", text)) < MIN_WORDS):
            found = [UNREAD]
        old = state.watches.get(task.id)
        if old and MARKED in old.needs:
            found = [MARKED, *found]
        fresh[task.id] = Watch(
            digest=_digest(task),
            needs=found,
            silenced=bool(old and old.silenced),
            document=bool(_DOCUMENT.search(fold_ascii(brief))),
            own=old.own if old else [],
            done=old.done if old else [],
        )
    return fresh


def _entry(course: str, task: Assignment, wanted: list[str], fmt: Fmt) -> str:
    due = when_text(task.due) if task.due else "sin fecha"
    return (
        f"{fmt.b(task.name)}\n{fmt.esc(clean_course_name(course))} · {fmt.code(due)}\n"
        f"Falta: {fmt.esc(', '.join(wanted))}\n"
        f"{fmt.code(f'/partes {task.id}')} · {fmt.code(f'/silenciar {task.id}')}"
    )


def format_found(
    snapshot: Snapshot, fresh: dict[int, Watch], now: datetime, *, html: bool = False
) -> str | None:
    """One message for the assignments just recognised as the owner's own work."""
    fmt = Fmt(html=html)
    entries = [
        _entry(course, task, fresh[task.id].missing(), fmt)
        for _, course, task in _open_tasks(snapshot, now)
        if task.id in fresh and fresh[task.id].needs and not fresh[task.id].silenced
    ]
    if not entries:
        return None
    return "\n\n".join(
        [
            f"🛠 {fmt.b('Esto lo tienes que hacer tú')}",
            *entries,
            f"No puedo completarlo por ti. Te avisaré {_windows()} antes, hasta que aparezca "
            "entregado en UEDi.",
        ]
    )


def _windows() -> str:
    names = [name for name, _ in reversed(HANDS_ON_WINDOWS)]
    return ", ".join(names[:-1]) + " y " + names[-1]


def command(
    store: HandsOnStore, snapshot: Snapshot | None, text: str, now: datetime, *, html: bool
) -> str:
    """/alertas, /alertar ID and /silenciar ID."""
    fmt = Fmt(html=html)
    if snapshot is None:
        return "Aún no hay datos de UEDi en la PC."
    parts = text.split()
    name = parts[0].split("@")[0].lower()
    tasks = {task.id: (course, task) for _, course, task in _open_tasks(snapshot, now)}
    state = store.load()
    if name == "/alertas":
        active = state.active()
        entries = [_entry(c, t, active[i], fmt) for i, (c, t) in tasks.items() if i in active]
        tail = f"Añade otra con {fmt.code('/alertar ID')}. Los ID están en /requisitos."
        return "\n\n".join([f"🛠 {fmt.b('Tareas que haces tú')}", *(entries or ["Ninguna."]), tail])
    if name == "/partes":
        return checklist(store, snapshot, text, now, html=html).text
    if len(parts) != 2 or not parts[1].isdecimal() or int(parts[1]) not in tasks:
        return f"Usa {fmt.code(f'{name} ID')} con una tarea pendiente que tenga fecha."
    course, task = tasks[int(parts[1])]
    watch = state.watches.get(task.id) or Watch(digest="")  # an empty digest is still read later
    if name == "/silenciar":
        state.watches[task.id] = watch.model_copy(update={"silenced": True})
        store.save(state)
        return f"🔕 {fmt.b(task.name)}: quedan solo los avisos normales de 24 h y 3 h."
    wanted = watch.needs if MARKED in watch.needs else [MARKED, *watch.needs]
    state.watches[task.id] = watch.model_copy(update={"silenced": False, "needs": wanted})
    store.save(state)
    entry = _entry(course, task, state.watches[task.id].missing(), fmt)
    return f"🔔 Te avisaré {_windows()} antes.\n\n{entry}"


def checklist(
    store: HandsOnStore, snapshot: Snapshot | None, text: str, now: datetime, *, html: bool = True
) -> TelegramReply:
    """/partes ID, /partes ID NUMBER (tick or untick) and /partes ID new part."""
    fmt = Fmt(html=html)
    words = text.split(maxsplit=2)
    tasks = {t.id: t for _, _, t in _open_tasks(snapshot, now)} if snapshot else {}
    if len(words) < 2 or not words[1].isdecimal() or int(words[1]) not in tasks:
        return TelegramReply(
            f"Usa {fmt.code('/partes ID')} con una tarea pendiente. Mira /alertas."
        )
    task, change = tasks[int(words[1])], words[2].strip() if len(words) > 2 else ""
    state = store.load()
    watch = state.watches.get(task.id) or Watch(digest="")
    if change:
        parts = watch.parts()
        if change.isdecimal():
            if not 1 <= int(change) <= len(parts):
                return TelegramReply("Esa parte no existe. Mira la lista con /partes ID.")
            part = parts[int(change) - 1]
            done = [d for d in watch.done if d != part]
            update = {"done": done if part in watch.done else [*done, part]}
        else:
            part = " ".join(change.split())[:MAX_PART_CHARS]
            if part in parts or len(parts) >= MAX_PARTS:
                return TelegramReply(f"Ya está en la lista o llegaste a {MAX_PARTS} partes.")
            # An assignment with parts of your own is yours: it gets the early reminders too.
            update = {"own": [*watch.own, part], "needs": watch.needs or [MARKED]}
        watch = watch.model_copy(update=update)
        state.watches[task.id] = watch
        store.save(state)
    parts = watch.parts()
    lines = [
        f"{'✅' if part in watch.done else '⬜'} {n}. {fmt.esc(part)}"
        for n, part in enumerate(parts, 1)
    ]
    blocks = [f"🧩 {fmt.b(task.name)}", "\n".join(lines) or "Aún no tiene partes."]
    if DOCUMENT in parts and DOCUMENT not in watch.done:
        blocks.append(f"El documento: {fmt.code(f'/hacer {task.id}')}")
    if parts and all(part in watch.done for part in parts):
        blocks.append("Ya tienes todo. Falta entregarlo en UEDi.")
    blocks.append(f"Añade otra parte con {fmt.code(f'/partes {task.id} descripción')}.")
    rows = [
        [
            {
                "text": f"{'↩️' if part in watch.done else '✅'} {n}. {part[:40]}",
                "callback_data": f"part:{task.id} {n}",
            }
        ]
        for n, part in enumerate(parts, 1)
    ]
    return TelegramReply("\n\n".join(blocks), {"inline_keyboard": rows} if rows else None)
