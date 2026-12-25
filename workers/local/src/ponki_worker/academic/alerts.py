"""Academic alerts for Telegram (ADR-0014): changes, reminders and a daily summary.

Built from the local snapshot. Reminders for assignments re-read the submission status first,
so one submitted after the last synchronization is not reminded. Messages are in Spanish: they
are read by the owner, not by code.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.academic.moodle import MoodleClient, MoodleError
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Snapshot, SnapshotStore, SyncChange, plain
from ponki_worker.errors import ConfigurationError
from ponki_worker.telegram import Fmt, clean_course_name

if TYPE_CHECKING:
    from ponki_worker.classes.notices import Notice

LOCAL = ZoneInfo("America/Guatemala")
WINDOWS = (("3 h", timedelta(hours=3)), ("24 h", timedelta(hours=24)))  # narrowest first
# Work only the owner can do is started late when it is remembered late (see handson.py).
HANDS_ON_WINDOWS = (
    ("1 h", timedelta(hours=1)),
    ("3 h", timedelta(hours=3)),
    ("6 h", timedelta(hours=6)),
    ("12 h", timedelta(hours=12)),
    ("24 h", timedelta(hours=24)),
    ("2 días", timedelta(days=2)),
    ("3 días", timedelta(days=3)),
)
SUMMARY_HOUR = 7
SUMMARY_DAYS = 7
PLAN_WEEKDAY = 6  # Sunday (0=Mon .. 6=Sun)
PLAN_HOUR = 8
PRACTICE_REMINDER_HOUR = 20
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
    practice_reminder_day: date | None = None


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


def fold_ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def _course_signature(name: str) -> tuple[str, str]:
    """(full normalized key, course prefix key) for matching class notices against UEDi courses."""
    parts = [p.strip() for p in name.split(" - ") if not _DATE_IN_TITLE.search(p)]
    cleaned = " - ".join(p for p in parts if p) or name
    cleaned = re.sub(r"^clase\s+magistral\s+", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = _SECTION_SUFFIX.sub("", cleaned).strip()
    folded = fold_ascii(cleaned)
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


def active_notices(store: SnapshotStore, notices: list[Notice]) -> list[Notice]:
    if not notices or not (full := store.load_all()):
        return notices
    prefs = store.visibility()
    courses = [(c, prefs.visible(c, full.taken_at)) for c in full.courses]

    def allowed(label: str) -> bool:
        matches = [active for c, active in courses if c.name.casefold() == label.casefold()]
        if not matches:
            matches = [active for c, active in courses if _same_course(label, c.name)]
        return not matches or any(matches)

    return [n for n in notices if allowed(n.course)]


def _tokens_and_numbers(text: str) -> tuple[set[str], set[str]]:
    folded = fold_ascii(text)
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
    snapshot: Snapshot,
    state: AlertState,
    now: datetime,
    notices: Iterable["Notice"] = (),
    hands_on: Collection[int] = (),
) -> list[tuple[str, Pending]]:
    """Each item once per window and due date; a changed date reminds again.

    ``hands_on`` assignments have more and earlier windows.
    """
    due = []
    for item in pending(snapshot, now, now + HANDS_ON_WINDOWS[-1][1], notices):
        mine = item.kind == "assign" and item.id in hands_on
        windows = HANDS_ON_WINDOWS if mine else WINDOWS
        window = next((name for name, size in windows if item.when - now <= size), None)
        if window is None:
            continue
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


STATUS_ES = {
    "submitted": "entregada",
    "draft": "borrador",
    "new": "pendiente",
    "reopened": "reabierta",
    "unknown": "sin estado",
}


def when_text(value: datetime, timed: bool = True) -> str:
    local = value.astimezone()
    return f"{DAYS[local.weekday()]} {local:%d/%m} " + (f"{local:%H:%M}" if timed else "sin hora")


def _day_heading(day: date, today: date) -> str:
    if day == today:
        return f"Hoy · {DAYS[day.weekday()]} {day:%d/%m}"
    if day == today + timedelta(days=1):
        return f"Mañana · {DAYS[day.weekday()]} {day:%d/%m}"
    return f"{DAYS[day.weekday()].capitalize()} {day:%d/%m}"


def _when_inline(value: datetime, today: date, timed: bool, fmt: Fmt) -> str:
    local = value.astimezone()
    day = local.date()
    if day == today:
        day_part = "Hoy"
    elif day == today + timedelta(days=1):
        day_part = "Mañana"
    else:
        day_part = f"{DAYS[day.weekday()].capitalize()} {day:%d/%m}"
    hour_part = fmt.code(f"{local:%H:%M}") if timed else fmt.code("Sin hora")
    return f"{day_part} {hour_part}"


def _left(value: datetime, now: datetime) -> str:
    minutes = max(0, int((value - now).total_seconds() // 60))
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"


def _format_sync_change(change: SyncChange, fmt: Fmt) -> str:
    when_suffix = f" {fmt.i(f'({when_text(change.when)})')}" if change.when else ""
    match change.kind:
        case "new_course":
            return "• 🆕 Nuevo curso"
        case "new_assignment":
            return f"• 📝 Nueva tarea: {fmt.esc(change.title)}{when_suffix}"
        case "due_changed":
            return f"• 🕒 Cambió fecha: {fmt.esc(change.title)}{when_suffix}"
        case "instructions_changed":
            return f"• ✏️ Cambió enunciado: {fmt.esc(change.title)}"
        case "status_changed":
            icon = "✅" if change.detail == "submitted" else "🔄"
            status = STATUS_ES.get(change.detail, change.detail)
            return f"• {icon} Estado: {fmt.esc(change.title)} → {fmt.esc(status)}"
        case "grade_updated":
            return f"• 📊 Nota actualizada: {fmt.esc(change.title)}"
        case "file_updated":
            return f"• 📄 Archivo: {fmt.code(change.title)}"
        case "event_new":
            return f"• 📌 Nuevo en tablero: {fmt.esc(change.title)}{when_suffix}"
        case "event_date_changed":
            return f"• 🕒 Cambió fecha: {fmt.esc(change.title)}{when_suffix}"


def format_reminders(
    items: list[tuple[Pending, bool | None]],
    now: datetime,
    *,
    hands_on: Mapping[int, list[str]] | None = None,
    html: bool = False,
) -> str:
    fmt = Fmt(html=html)
    today = now.astimezone().date()
    blocks = [f"⏰ {fmt.b('Vence pronto')}"]
    for item, live in items:
        urgent = item.when - now <= WINDOWS[0][1]
        dot = "🔴" if urgent else "🟡"
        badge = "" if item.kind == "assign" else f" {fmt.i(f'({kind_name(item.kind)})')}"
        left = f" · {fmt.i(f'faltan {_left(item.when, now)}')}" if item.timed else ""
        course = fmt.esc(clean_course_name(item.course))
        when_txt = _when_inline(item.when, today, item.timed, fmt)
        entry = [
            f"{dot} {fmt.b(item.name)}{badge}{left}",
            f"{course} · {when_txt}",
        ]
        if item.kind == "assign" and (wanted := (hands_on or {}).get(item.id)):
            entry.append(f"🛠 La haces tú · {fmt.esc(', '.join(wanted))}")
            entry.append(fmt.code(f"/silenciar {item.id}"))
        if item.kind == "assign" and live is None:
            entry.append(fmt.i("⚠️ No pude confirmar en UEDi si ya la entregaste"))
        blocks.append("\n".join(entry))
    return "\n\n".join(blocks)


def format_changes(
    changes: Sequence[SyncChange | str], warnings: Sequence[str], *, html: bool = False
) -> str | None:
    if not changes and not warnings:
        return None
    fmt = Fmt(html=html)
    count = len(changes)
    if count == 1:
        header = f"📚 {fmt.b('1 cambio en UEDi')}"
    elif count > 1:
        header = f"📚 {fmt.b(f'{count} cambios en UEDi')}"
    else:
        header = f"⚠️ {fmt.b('Avisos de UEDi')}"

    sections = [header]
    visible = list(changes[:MAX_LINES])
    extra = max(0, count - MAX_LINES)

    structured = [c for c in visible if isinstance(c, SyncChange)]
    if visible and len(structured) == len(visible):
        grouped: dict[str, list[SyncChange]] = {}
        for change in structured:
            label = clean_course_name(change.course) or "General"
            grouped.setdefault(label, []).append(change)
        for course_label, group in grouped.items():
            lines = [fmt.b(course_label), *(_format_sync_change(c, fmt) for c in group)]
            sections.append("\n".join(lines))
    elif visible:
        sections.append(
            "\n".join(
                _format_sync_change(c, fmt) if isinstance(c, SyncChange) else f"• {fmt.esc(c)}"
                for c in visible
            )
        )

    if extra:
        sections.append(fmt.i(f"… y {extra} más (ponki academic tasks)"))

    if warnings:
        warn_lines = [
            f"⚠️ {fmt.b('Avisos de sincronización')}",
            *(f"• {fmt.esc(w)}" for w in warnings),
        ]
        sections.append("\n".join(warn_lines))

    return "\n\n".join(sections)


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


def practice_reminder_due(
    state: AlertState, now: datetime, *, hour: int = PRACTICE_REMINDER_HOUR
) -> bool:
    """Once per evening (Guatemala time) from ``hour`` onwards until all practices are done."""
    local = now.astimezone(LOCAL)
    return local.hour >= hour and state.practice_reminder_day != local.date()


def format_summary(
    snapshot: Snapshot,
    now: datetime,
    *,
    days: int = SUMMARY_DAYS,
    notices: Iterable["Notice"] = (),
    html: bool = False,
) -> str:
    fmt = Fmt(html=html)
    items = pending(snapshot, now, now + timedelta(days=days), notices)
    today = now.astimezone().date()
    if items:
        noun = "pendiente" if len(items) == 1 else "pendientes"
        header = f"☀️ {fmt.b(f'Próximos {days} días')} {fmt.i(f'({len(items)} {noun})')}"
    else:
        header = f"☀️ {fmt.b(f'Próximos {days} días')}"

    sections = [header]
    if not items:
        sections.append("✅ Nada pendiente en UEDi ni anunciado en clase.")
    else:
        visible = items[:MAX_LINES]
        extra = len(items) - len(visible)
        by_day: dict[date, list[Pending]] = {}
        for item in visible:
            by_day.setdefault(item.when.astimezone().date(), []).append(item)
        for day_date, day_items in by_day.items():
            lines = [fmt.b(_day_heading(day_date, today))]
            for item in day_items:
                local = item.when.astimezone()
                hour = f"{local:%H:%M}" if item.timed else "Sin hora"
                kind = "" if item.kind == "assign" else f" {fmt.i(f'({kind_name(item.kind)})')}"
                course = fmt.i(clean_course_name(item.course))
                lines.append(f"• {fmt.code(hour)} {fmt.b(item.name)}{kind}\n  {course}")
            sections.append("\n".join(lines))
        if extra:
            sections.append(fmt.i(f"… y {extra} más (ponki academic tasks)"))

    age = now - snapshot.taken_at
    if age > STALE_AFTER:
        hours = int(age.total_seconds() // 3600)
        sections.append(fmt.i(f"⚠️ Datos de hace {hours} h: la PC no sincronizó."))
    return "\n\n".join(sections)


def is_quiet(now: datetime) -> bool:
    return now.astimezone().hour in QUIET_HOURS


def utcnow() -> datetime:
    return datetime.now(UTC)
