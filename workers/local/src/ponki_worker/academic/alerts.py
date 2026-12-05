"""Academic alerts for Telegram (ADR-0014): changes, reminders and a daily summary.

Built from the local snapshot. Reminders for assignments re-read the submission status first,
so one submitted after the last synchronization is not reminded. Messages are in Spanish: they
are read by the owner, not by code.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.academic.moodle import MoodleClient, MoodleError
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Snapshot, plain
from ponki_worker.errors import ConfigurationError

if TYPE_CHECKING:
    from ponki_worker.classes.notices import Notice

LOCAL = ZoneInfo("America/Guatemala")
WINDOWS = (("3 h", timedelta(hours=3)), ("24 h", timedelta(hours=24)))  # narrowest first
SUMMARY_HOUR = 7
SUMMARY_DAYS = 7
PLAN_WEEKDAY = 6  # Sunday (0=Mon .. 6=Sun)
PLAN_HOUR = 8
MAX_LINES = 30
STALE_AFTER = timedelta(hours=13)
QUIET_HOURS = range(0, 7)  # sent without sound
KEEP_KEYS = timedelta(days=30)
DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
_DATE_IN_TITLE = re.compile(r"\d{4}[\uff0f/-]\d{2}[\uff0f/-]\d{2}")
_SECTION_SUFFIX = re.compile(r"(?:\s*-\s*|\s+)Secci[oó]n\s+\S+\s*$", re.IGNORECASE)
_ORDINALS = {
    "primer": "1",
    "primero": "1",
    "primera": "1",
    "1er": "1",
    "1ro": "1",
    "1ra": "1",
    "segundo": "2",
    "segunda": "2",
    "2do": "2",
    "2da": "2",
    "tercer": "3",
    "tercero": "3",
    "tercera": "3",
    "3er": "3",
    "3ro": "3",
    "3ra": "3",
    "cuarto": "4",
    "cuarta": "4",
    "4to": "4",
    "4ta": "4",
    "quinto": "5",
    "quinta": "5",
    "5to": "5",
    "5ta": "5",
}
_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "ht": ("hoja", "trabajo"),
    "hojas": ("hoja",),
    "pr": ("practica",),
    "prac": ("practica",),
    "practicas": ("practica",),
    "lab": ("laboratorio",),
    "proy": ("proyecto",),
    "proyectos": ("proyecto",),
    "tareas": ("tarea",),
    "entregas": ("entrega",),
    "ex": ("examen",),
    "exam": ("examen",),
    "examenes": ("examen",),
    "parciales": ("parcial",),
    "corto": ("quiz",),
    "cortos": ("quiz",),
    "cuestionario": ("quiz",),
    "cuestionarios": ("quiz",),
}
_STOPWORDS = frozenset(
    {
        "de",
        "del",
        "la",
        "el",
        "los",
        "las",
        "un",
        "una",
        "en",
        "por",
        "para",
        "con",
        "sin",
        "al",
        "se",
        "que",
        "su",
        "sus",
        "uedi",
        "cierra",
        "fecha",
        "clase",
        "er",
        "ro",
        "ra",
        "do",
        "da",
        "to",
        "ta",
    }
)
KINDS = {
    "quiz": "cuestionario",
    "forum": "foro",
    "resource": "material",
    "page": "página",
    "url": "enlace",
    "lesson": "lección",
    "workshop": "taller",
    "choice": "consulta",
    "feedback": "encuesta",
    "h5pactivity": "H5P",
    "class": "anunciado en clase",
}


def kind_name(module: str) -> str:
    return KINDS.get(module, module or "otra")


class AlertState(BaseModel):
    reminded: dict[str, AwareDatetime] = {}
    summary_day: date | None = None
    plan_week: str | None = None


class AlertStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "academic" / "alerts.json"

    def load(self) -> AlertState:
        try:
            return AlertState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return AlertState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; delete it") from None

    def save(self, state: AlertState, now: datetime) -> None:
        state.reminded = {k: v for k, v in state.reminded.items() if now - v < KEEP_KEYS}
        write_private(self.path, state.model_dump_json(indent=2))


@dataclass(frozen=True)
class Pending:
    kind: str  # "assign" or the Moodle module of a dashboard event
    id: int
    course: str
    name: str
    when: datetime
    timed: bool = True

    @property
    def label(self) -> str:
        if self.kind == "class":
            return "Anunciado en clase"
        return "Tarea" if self.kind == "assign" else f"Actividad ({kind_name(self.kind)})"


def _fold_ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def _course_signature(name: str) -> tuple[str, str]:
    """(full normalized key, course prefix key) for matching class notices against UEDi courses."""
    parts = [p.strip() for p in name.split(" - ") if not _DATE_IN_TITLE.search(p)]
    cleaned = " - ".join(p for p in parts if p) or name
    cleaned = re.sub(r"^clase\s+magistral\s+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = _SECTION_SUFFIX.sub("", cleaned).strip()
    folded = _fold_ascii(cleaned)
    words = re.findall(r"[a-z0-9]+", folded)
    full = "".join(words)
    prefix = "".join(w if w.isdigit() else w[0] for w in words)
    return full, prefix


def _same_course(notice_course: str, uedi_course: str) -> bool:
    n_full, n_prefix = _course_signature(notice_course)
    u_full, u_prefix = _course_signature(uedi_course)
    if not n_full or not u_full:
        return False
    return n_full in (u_full, u_prefix) or u_full == n_prefix


def _tokens_and_numbers(text: str) -> tuple[set[str], set[str]]:
    folded = _fold_ascii(text)
    tokens: set[str] = set()
    numbers: set[str] = set()
    for word in re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", folded):
        if word in _ORDINALS:
            numbers.add(_ORDINALS[word])
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", word):
            numbers.add(word.lstrip("0") or "0")
            continue
        for piece in re.findall(r"[a-z]+|\d+(?:\.\d+)?", word):
            if piece in _ORDINALS:
                numbers.add(_ORDINALS[piece])
            elif re.fullmatch(r"\d+(?:\.\d+)?", piece):
                numbers.add(piece.lstrip("0") or "0")
            elif piece in _EXPANSIONS:
                tokens.update(_EXPANSIONS[piece])
            elif len(piece) >= 3 and piece not in _STOPWORDS:
                tokens.add(piece)
    return tokens, numbers


def _exam_subtype(tokens: set[str], kind_or_module: str) -> str | None:
    if "final" in tokens:
        return "final"
    if "parcial" in tokens:
        return "parcial"
    if "quiz" in tokens or kind_or_module == "quiz":
        return "quiz"
    if "examen" in tokens or "evaluacion" in tokens or kind_or_module == "examen":
        return "examen"
    return None


def _matches_uedi_item(
    notice: "Notice",
    uedi_course: str,
    uedi_title: str,
    uedi_when: datetime,
    uedi_module: str,
) -> bool:
    if not _same_course(notice.course, uedi_course):
        return False
    day_diff = abs((uedi_when.astimezone(LOCAL).date() - notice.when.astimezone(LOCAL).date()).days)
    if day_diff > 1:
        return False
    n_tokens, n_nums = _tokens_and_numbers(notice.what)
    u_tokens, u_nums = _tokens_and_numbers(uedi_title)
    if n_nums and u_nums and not (n_nums & u_nums):
        return False
    n_exam = _exam_subtype(n_tokens, notice.kind)
    u_exam = _exam_subtype(u_tokens, uedi_module)
    if (n_exam is None) != (u_exam is None):
        return False
    specific = ("parcial", "quiz", "final")
    if n_exam in specific and u_exam in specific and n_exam != u_exam:
        return False
    shared_tokens = n_tokens & u_tokens
    shared_nums = n_nums & u_nums
    if day_diff == 0:
        return bool(shared_tokens or shared_nums or (n_exam is not None and u_exam is not None))
    return bool(shared_tokens and (shared_nums or (n_exam is not None and u_exam is not None)))


def covered_by_uedi(notice: "Notice", snapshot: Snapshot | None) -> str | None:
    """Matching UEDi item name if a class notice is already in UEDi (ADR-0023), else None."""
    if snapshot is None:
        return None
    for course in snapshot.courses:
        for task in course.assignments:
            if task.due and _matches_uedi_item(notice, course.name, task.name, task.due, "assign"):
                return task.name
    for event in snapshot.events or []:
        if event.module != "assign" and _matches_uedi_item(
            notice, event.course, event.name, event.when, event.module
        ):
            return event.name
    return None


def unmatched_notices(snapshot: Snapshot | None, notices: Iterable["Notice"]) -> list["Notice"]:
    """Class notices that do not duplicate an existing UEDi assignment or event."""
    return [n for n in notices if covered_by_uedi(n, snapshot) is None]


def pending(
    snapshot: Snapshot, start: datetime, end: datetime, notices: Iterable["Notice"] = ()
) -> list[Pending]:
    """Unsubmitted assignments, other dashboard activities and unmatched dates announced in class
    (ADR-0020, ADR-0023), due in (start, end]."""
    found = [
        Pending("assign", a.id, c.name, a.name, a.due)
        for c in snapshot.courses
        for a in c.assignments
        if a.due and start < a.due <= end and a.status != "submitted"
    ]
    found += [
        Pending(e.module, e.id, e.course, e.name, e.when)
        for e in snapshot.events or []
        if e.module != "assign" and start < e.when <= end  # assignments come from above
    ]
    found += [
        Pending("class", n.number, n.course, n.what, n.when, n.timed)
        for n in unmatched_notices(snapshot, notices)
        if start < n.when <= end
    ]
    return sorted(found, key=lambda p: p.when)


def reminders(
    snapshot: Snapshot, state: AlertState, now: datetime, notices: Iterable["Notice"] = ()
) -> list[tuple[str, Pending]]:
    """Each item once per window and due date; a changed date reminds again."""
    due = []
    for item in pending(snapshot, now, now + WINDOWS[-1][1], notices):
        window = next(name for name, size in WINDOWS if item.when - now <= size)
        key = f"{item.kind}:{item.id}:{int(item.when.timestamp())}:{window}"
        if key not in state.reminded:
            due.append((key, item))
    return due


async def still_pending(client: MoodleClient, assignment_id: int) -> bool | None:
    """Live submission status; None when Moodle cannot tell."""
    try:
        status = await client.call("mod_assign_get_submission_status", assignid=assignment_id)
    except MoodleError:
        return None
    attempt = status.get("lastattempt") or {}
    submission = attempt.get("submission") or attempt.get("teamsubmission") or {}
    state = plain(submission.get("status"))
    return None if not state else state != "submitted"


def _when(value: datetime, timed: bool = True) -> str:
    local = value.astimezone()
    return f"{DAYS[local.weekday()]} {local:%d/%m} " + (f"{local:%H:%M}" if timed else "sin hora")


def _left(value: datetime, now: datetime) -> str:
    minutes = max(0, int((value - now).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def _limit(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_LINES:
        return lines
    return [*lines[:MAX_LINES], f"… y {len(lines) - MAX_LINES} más (ponki academic tasks)"]


def format_reminders(items: list[tuple[Pending, bool | None]], now: datetime) -> str:
    lines = ["⏰ Vence pronto"]
    for item, live in items:
        lines.append(f"• {item.label}: {item.name}")
        left = f" · faltan {_left(item.when, now)}" if item.timed else ""
        lines.append(f"  {item.course} · {_when(item.when, item.timed)}{left}")
        if item.kind == "assign" and live is None:
            lines.append("  (no pude confirmar en UEDi si ya la entregaste)")
    return "\n".join(lines)


def format_changes(changes: list[str], warnings: list[str]) -> str | None:
    if not changes and not warnings:
        return None
    lines = [f"📚 UEDi: {len(changes)} cambio(s)"] if changes else ["📚 UEDi"]
    lines += _limit([f"• {change}" for change in changes])
    lines += [f"! {warning}" for warning in warnings]
    return "\n".join(lines)


def summary_due(state: AlertState, now: datetime) -> bool:
    local = now.astimezone()
    return local.hour >= SUMMARY_HOUR and state.summary_day != local.date()


def iso_week(now: datetime) -> str:
    iso = now.astimezone(LOCAL).date().isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def plan_due(state: AlertState, now: datetime) -> bool:
    """Once per ISO week, on Sunday from PLAN_HOUR onwards (Guatemala time)."""
    local = now.astimezone(LOCAL)
    return (
        local.weekday() == PLAN_WEEKDAY
        and local.hour >= PLAN_HOUR
        and state.plan_week != iso_week(now)
    )


def format_summary(
    snapshot: Snapshot,
    now: datetime,
    *,
    days: int = SUMMARY_DAYS,
    notices: Iterable["Notice"] = (),
) -> str:
    items = pending(snapshot, now, now + timedelta(days=days), notices)
    lines = [f"☀️ Próximos {days} días"]
    if not items:
        lines.append("Nada pendiente en UEDi ni anunciado en clase.")
    day = None
    body = []
    for item in items:
        local = item.when.astimezone()
        if local.date() != day:
            day = local.date()
            body.append(f"{DAYS[local.weekday()]} {local:%d/%m}")
        kind = "" if item.kind == "assign" else f" ({kind_name(item.kind)})"
        hour = f"{local:%H:%M}" if item.timed else "--:--"
        body.append(f"  {hour} {item.name}{kind} — {item.course}")
    lines += _limit(body)
    age = now - snapshot.taken_at
    if age > STALE_AFTER:
        lines.append(f"(datos de hace {int(age.total_seconds() // 3600)} h: la PC no sincronizó)")
    return "\n".join(lines)


def is_quiet(now: datetime) -> bool:
    return now.astimezone().hour in QUIET_HOURS


def utcnow() -> datetime:
    return datetime.now(UTC)
