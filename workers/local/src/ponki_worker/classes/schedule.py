"""The owner's class schedule: which Meet to enter and when (ADR-0034)."""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Course
from ponki_worker.classes.transcript import LOCAL
from ponki_worker.errors import ConfigurationError
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.telegram import Fmt

EARLY = timedelta(minutes=6)  # the notice goes out before entering
CALENDAR_BASE = 100_000  # numbers from here on come from the calendar
GRACE = timedelta(minutes=10)  # classes run over
MAX_LENGTH = timedelta(hours=5)
DAYS = ("lun", "mar", "mie", "jue", "vie", "sab", "dom")
LINK = re.compile(
    r"(?:https://)?meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})/?(?:\?authuser=([0-9]))?"
)
_HOURS = re.compile(r"(\d{1,2}):(\d{2})\s*[-\u2013]\s*(\d{1,2}):(\d{2})")
HELP = (
    "Para agregar una clase: /horario ID_CURSO días horas enlace\n"
    "Ejemplo: /horario 123 lun mie 07:10-08:50 https://meet.google.com/abc-defg-hij\n"
    "El ID está en /cursos. Si usas varias cuentas de Google, agrega ?authuser=1 al enlace.\n"
    "Para quitar una: /horario quitar N"
)


class Slot(BaseModel):
    model_config = ConfigDict(extra="ignore")

    number: int
    course: str
    days: list[int]
    start: time
    end: time
    code: str
    account: str = ""
    on: date | None = None  # one class of the calendar; None: every week
    skipped: date | None = None  # the owner does not want this day
    done: date | None = None  # already followed this day

    @property
    def link(self) -> str:
        return f"https://meet.google.com/{self.code}" + (
            f"?authuser={self.account}" if self.account else ""
        )

    def window(self, day: date) -> tuple[datetime, datetime]:
        return (
            datetime.combine(day, self.start, tzinfo=LOCAL),
            datetime.combine(day, self.end, tzinfo=LOCAL),
        )


class Schedule(BaseModel):
    model_config = ConfigDict(extra="ignore")

    next: int = 1
    slots: list[Slot] = []
    refreshed: AwareDatetime | None = None  # last good reading of the calendar
    warned: bool = False

    def due(self, now: datetime) -> Slot | None:
        today = now.astimezone(LOCAL).date()
        for slot in sorted(self.slots, key=lambda s: s.start):
            start, end = slot.window(today)
            if (
                today.weekday() in slot.days
                and slot.on in (None, today)
                and today not in (slot.skipped, slot.done)
                and start - EARLY <= now < end
            ):
                return slot
        return None


class ScheduleStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "classes" / "schedule.json"

    def load(self) -> Schedule:
        try:
            return Schedule.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Schedule()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; delete it") from None

    def save(self, schedule: Schedule) -> None:
        write_private(self.path, schedule.model_dump_json(indent=2))

    def mark(self, number: int, **changes: Any) -> Slot | None:
        schedule = self.load()
        for index, slot in enumerate(schedule.slots):
            if slot.number == number:
                schedule.slots[index] = slot.model_copy(update=changes)
                self.save(schedule)
                return schedule.slots[index]
        return None

    def skipped(self, number: int, day: date) -> bool:
        """Also true when the class was removed from the schedule meanwhile."""
        slot = next((s for s in self.load().slots if s.number == number), None)
        return slot is None or slot.skipped == day


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()


def parse(args: str, courses: Sequence[Course]) -> Slot | str:
    """The new class, or what is wrong with the message."""
    course_id, _, rest = args.partition(" ")
    course = next((c for c in courses if str(c.id) == course_id), None)
    if course is None:
        return "No encontré ese curso activo. Consulta su ID en /cursos."
    link = next((m for word in rest.split() if (m := LINK.fullmatch(word))), None)
    if link is None:
        return "Falta el enlace de Meet, por ejemplo https://meet.google.com/abc-defg-hij"
    rest = rest.replace(link[0], " ")
    hours = _HOURS.search(rest)
    if hours is None:
        return "Faltan las horas, por ejemplo 07:10-08:50"
    try:
        start, end = time(int(hours[1]), int(hours[2])), time(int(hours[3]), int(hours[4]))
    except ValueError:
        return "Esas horas no son válidas. Usa el formato de 24 horas, como 14:00-15:40"
    today = date(2026, 1, 1)
    length = datetime.combine(today, end) - datetime.combine(today, start)
    if not timedelta(0) < length <= MAX_LENGTH:
        return "La clase debe terminar después de empezar y durar como máximo 5 horas."
    words = [w for w in re.split(r"[\s,]+", _HOURS.sub(" ", rest)) if w]
    if not words or any(len(w) < 3 or _fold(w)[:3] not in DAYS for w in words):
        return "Faltan los días, por ejemplo: lun mie vie"
    days = sorted({DAYS.index(_fold(w)[:3]) for w in words})
    return Slot(
        number=0, course=course.name, days=days, start=start, end=end,
        code=link[1], account=link[2] or "",
    )  # fmt: skip


def describe(slot: Slot) -> str:
    days = " ".join(DAYS[d] for d in slot.days) + (f" {slot.on:%d/%m}" if slot.on else "")
    return f"{slot.course} · {days} {slot.start:%H:%M}-{slot.end:%H:%M}"


def command(
    store: ScheduleStore, courses: Sequence[Course], text: str, *, html: bool
) -> TelegramReply:
    fmt = Fmt(html=html)
    args = " ".join(text.split()[1:])
    schedule = store.load()
    if remove := re.fullmatch(r"quitar (\d{1,6})", args):
        if int(remove[1]) >= CALENDAR_BASE:
            return TelegramReply("Esa clase viene de tu calendario. Cámbiala allí.")
        kept = [s for s in schedule.slots if s.number != int(remove[1])]
        if len(kept) == len(schedule.slots):
            return TelegramReply("No encontré esa clase. Consulta /horario.")
        schedule.slots = kept
        store.save(schedule)
        return TelegramReply("Listo, quité esa clase del horario.")
    if args:
        slot = parse(args, courses)
        if isinstance(slot, str):
            return TelegramReply(fmt.esc(slot))
        slot = slot.model_copy(update={"number": schedule.next})
        schedule.next += 1
        schedule.slots.append(slot)
        store.save(schedule)
        return TelegramReply(
            f"✅ {fmt.esc(describe(slot))}\n"
            "La PC entrará a esa hora con micrófono y cámara apagados. Aparecerás como "
            "conectado y no responderé por ti. Te aviso antes, por si no quieres entrar."
        )
    if not schedule.slots:
        empty = (
            "Tu calendario no tiene clases con Meet en los próximos días"
            if schedule.refreshed
            else "Aún no hay clases en tu horario"
        )
        return TelegramReply(f"{fmt.b(empty)}\n{fmt.esc(HELP)}")
    today = datetime.now(LOCAL).date()
    lines = [
        f"{s.number}. {fmt.esc(describe(s))}" if s.on is None else f"• {fmt.esc(describe(s))}"
        for s in schedule.slots
        if s.on is None or s.on >= today
    ]
    if schedule.refreshed:
        lines.append(fmt.i(f"Calendario leído: {schedule.refreshed.astimezone(LOCAL):%d/%m %H:%M}"))
    return TelegramReply("\n".join([fmt.b("🗓 Tu horario"), *lines, "", fmt.esc(HELP)]))


def skip_button(slot: Slot, day: date, label: str) -> dict[str, Any]:
    data = f"attend:skip {slot.number} {day:%Y%m%d}"
    return {"inline_keyboard": [[{"text": label, "callback_data": data}]]}


def skip(store: ScheduleStore, data: str) -> str:
    found = re.fullmatch(r"attend:skip (\d{1,6}) (\d{8})", data)
    if found is None:
        return "Ese botón ya no es válido."
    try:
        day = datetime.strptime(found[2], "%Y%m%d").replace(tzinfo=LOCAL).date()
    except ValueError:
        return "Ese botón ya no es válido."
    if day != datetime.now(LOCAL).date():
        return "Ese botón es de otro día."
    if store.mark(int(found[1]), skipped=day) is None:
        return "Esa clase ya no está en tu horario."
    return "Listo. Hoy no entro a esa clase; si ya estaba dentro, salgo en unos segundos."
