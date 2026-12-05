"""Academic alerts for Telegram (ADR-0014): changes, reminders and a daily summary.

Built from the local snapshot. Reminders for assignments re-read the submission status first,
so one submitted after the last synchronization is not reminded. Messages are in Spanish: they
are read by the owner, not by code.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.academic.moodle import MoodleClient, MoodleError
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Snapshot, plain
from ponki_worker.errors import ConfigurationError

if TYPE_CHECKING:
    from ponki_worker.classes.notices import Notice

WINDOWS = (("3 h", timedelta(hours=3)), ("24 h", timedelta(hours=24)))  # narrowest first
SUMMARY_HOUR = 7
SUMMARY_DAYS = 7
MAX_LINES = 30
STALE_AFTER = timedelta(hours=13)
QUIET_HOURS = range(0, 7)  # sent without sound
KEEP_KEYS = timedelta(days=30)
DAYS = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")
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


def pending(
    snapshot: Snapshot, start: datetime, end: datetime, notices: Iterable["Notice"] = ()
) -> list[Pending]:
    """Unsubmitted assignments, other dashboard activities and dates announced in class
    (ADR-0020), due in (start, end]."""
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
        for n in notices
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
