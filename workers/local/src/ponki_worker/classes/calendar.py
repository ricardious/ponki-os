"""Classes from the owner's Google Calendar, through its private read-only iCal address (ADR-0034).

The address is a secret: whoever has it reads the calendar. It stays in the config directory
(0600) and never appears in messages or errors. From the calendar only the classes of active
courses are kept, without descriptions or guests.
"""

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Course
from ponki_worker.classes.schedule import CALENDAR_BASE, LINK, MAX_LENGTH, ScheduleStore, Slot
from ponki_worker.classes.transcript import LOCAL, title_of
from ponki_worker.classes.watch import my_course
from ponki_worker.errors import ConfigurationError

AHEAD = timedelta(days=8)
EVERY = timedelta(minutes=25)
STALE = timedelta(days=1)
MAX_BYTES = 30 << 20
_ADDRESS = re.compile(
    r"https://calendar\.google\.com/calendar/ical/([^/\s?#]+)/private-[A-Za-z0-9]+/basic\.ics"
)
_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


class Access(BaseModel):
    url: SecretStr
    account: str = ""

    @property
    def owner(self) -> str:
        found = _ADDRESS.fullmatch(self.url.get_secret_value())
        return unquote(found[1]).casefold() if found else ""


class AccessStore:
    def __init__(self, config_dir: Path) -> None:
        self.path = config_dir / "calendar.json"

    def load(self) -> Access | None:
        try:
            if self.path.stat().st_mode & 0o077:
                raise ConfigurationError(f"{self.path} must be private: chmod 600 {self.path}")
            access = Access.model_validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return None
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable; configure it again") from None
        return self.check(access)

    @staticmethod
    def check(access: Access) -> Access:
        if not access.owner:
            raise ConfigurationError(
                "that is not a secret iCal address: it starts with "
                "https://calendar.google.com/calendar/ical/ and ends with /basic.ics"
            )
        return access

    def save(self, access: Access) -> None:
        self.check(access)
        body = {"url": access.url.get_secret_value(), "account": access.account}
        write_private(self.path, json.dumps(body))

    def forget(self) -> None:
        self.path.unlink(missing_ok=True)


def download(access: Access, transport: httpx.BaseTransport | None = None) -> str:
    try:
        with (
            httpx.Client(transport=transport, timeout=30, follow_redirects=False) as client,
            client.stream("GET", access.url.get_secret_value()) as answer,
        ):
            if answer.status_code != 200:
                raise ConfigurationError(
                    f"Google Calendar answered {answer.status_code}; if you reset the secret "
                    "address, run: ponki classes calendar --set"
                )
            data = bytearray()
            for chunk in answer.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    raise ConfigurationError("the calendar is too large")
    except httpx.HTTPError:  # its text carries the address
        raise ConfigurationError("could not reach Google Calendar") from None
    text = data.decode("utf-8", "replace")
    if not text.lstrip().startswith("BEGIN:VCALENDAR"):
        raise ConfigurationError("Google did not answer with a calendar")
    return text


# ---------------------------------------------------------------- iCal


@dataclass
class _Line:
    params: dict[str, str]
    value: str


@dataclass
class Event:
    fields: dict[str, list[_Line]] = field(default_factory=dict)

    def text(self, name: str) -> str:
        lines = self.fields.get(name)
        value = lines[0].value if lines else ""
        return re.sub(r"\\([\\;,nN])", lambda m: " " if m[1] in "nN" else m[1], value)

    def times(self, name: str) -> list[datetime]:
        found = []
        for line in self.fields.get(name, []):
            for value in line.value.split(","):
                if (when := _moment(value, line.params.get("TZID", ""))) is not None:
                    found.append(when)
        return found

    def time(self, name: str) -> datetime | None:
        return next(iter(self.times(name)), None)


def _moment(value: str, zone: str) -> datetime | None:
    """None for whole days, which are not classes, and for what cannot be placed."""
    try:
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        tz = ZoneInfo(zone) if zone else LOCAL
        return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=tz)
    except (ValueError, OSError, KeyError):  # an unknown zone is a KeyError
        return None


def events(text: str) -> Iterator[Event]:
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    current: Event | None = None
    nested = 0
    for raw in unfolded.splitlines():
        if raw == "BEGIN:VEVENT":
            current, nested = Event(), 0
        elif current is None:
            continue
        elif raw == "END:VEVENT":
            yield current
            current = None
        elif raw.startswith("BEGIN:"):  # alarms carry their own fields
            nested += 1
        elif raw.startswith("END:"):
            nested -= 1
        elif not nested:
            head, params, value = _split(raw)
            current.fields.setdefault(head, []).append(_Line(params, value))


def _split(raw: str) -> tuple[str, dict[str, str], str]:
    match = re.match(r'((?:[^":]|"[^"]*")*):(.*)', raw, re.S)
    if match is None:
        return "", {}, ""
    name, *rest = re.findall(r'(?:[^";]|"[^"]*")+', match[1]) or [""]
    params = {}
    for part in rest:
        key, _, value = part.partition("=")
        params[key.upper()] = value.strip('"')
    return name.upper(), params, match[2]


def starts(event: Event, first: datetime, last: datetime) -> list[datetime]:
    """When an event begins between two moments. Weekly and daily rules, as classes use."""
    begin = event.time("DTSTART")
    if begin is None:
        return []
    rule = dict(p.split("=", 1) for p in event.text("RRULE").split(";") if "=" in p)
    if not rule:
        return [begin] if first <= begin <= last else []
    if rule.get("FREQ") not in ("WEEKLY", "DAILY"):
        return []
    try:
        interval, count = max(1, int(rule.get("INTERVAL", 1))), int(rule.get("COUNT", 0))
    except ValueError:
        return []
    until = last
    if raw := rule.get("UNTIL"):
        limit = _moment(raw if "T" in raw else f"{raw}T235959", str(begin.tzinfo))
        if limit is None:
            return []
        until = min(last, limit)
    weekly = rule["FREQ"] == "WEEKLY"
    named = {_DAYS.index(d) for d in rule.get("BYDAY", "").split(",") if d in _DAYS}
    days = named or ({begin.weekday()} if weekly else set(range(7)))
    offset = begin.weekday() if rule.get("WKST", "MO") != "SU" else (begin.weekday() + 1) % 7
    skipped = {w.astimezone(UTC) for w in event.times("EXDATE")}
    found, seen, step = [], 0, 0
    while (when := begin + timedelta(days=step)) <= until:  # wall time: keeps the local hour
        turn = (step + offset) // 7 if weekly else step
        if turn % interval == 0 and when.weekday() in days:
            seen += 1
            if count and seen > count:
                break
            if when >= first and when.astimezone(UTC) not in skipped:
                found.append(when)
        step += 1
    return found


def _declined(event: Event, owner: str) -> bool:
    return any(
        line.params.get("PARTSTAT", "").upper() == "DECLINED"
        and line.value.casefold().removeprefix("mailto:") == owner
        for line in event.fields.get("ATTENDEE", [])
    )


def _meeting(event: Event) -> str:
    for name in ("X-GOOGLE-CONFERENCE", "LOCATION", "DESCRIPTION"):
        if found := LINK.search(event.text(name)):
            return found[1]
    return ""


@dataclass
class Reading:
    slots: list[Slot] = field(default_factory=list)
    others: set[str] = field(default_factory=set)  # titles with Meet that match no course


def read(text: str, access: Access, courses: Sequence[Course], now: datetime) -> Reading:
    every = list(events(text))
    moved: dict[str, set[datetime]] = {}  # occurrences with their own version
    for event in every:
        if (original := event.time("RECURRENCE-ID")) is not None:
            moved.setdefault(event.text("UID"), set()).add(original.astimezone(UTC))
    result, taken = Reading(), set()
    today = datetime.combine(now.astimezone(LOCAL).date(), datetime.min.time(), tzinfo=LOCAL)
    for event in every:
        begin, end = event.time("DTSTART"), event.time("DTEND")
        code = _meeting(event)
        if (
            begin is None
            or end is None
            or not code
            or event.text("STATUS").upper() == "CANCELLED"
            or _declined(event, access.owner)
        ):
            continue
        original = event.time("RECURRENCE-ID")
        length = end.astimezone(UTC) - begin.astimezone(UTC)
        for when in starts(event, today, now + AHEAD):
            if original is None and when.astimezone(UTC) in moved.get(event.text("UID"), ()):
                continue
            title = title_of(event.text("SUMMARY"))
            course = my_course(title, courses)
            if course is None:
                result.others.add(title)
                continue
            local, close = when.astimezone(LOCAL), (when.astimezone(UTC) + length)
            close = close.astimezone(LOCAL)
            if close.date() != local.date() or not timedelta(0) < length <= MAX_LENGTH:
                continue
            if (code, local) in taken:
                continue
            taken.add((code, local))
            key = f"{event.text('UID')}|{(original or when).astimezone(UTC).isoformat()}"
            number = int(hashlib.sha256(key.encode()).hexdigest(), 16) % (CALENDAR_BASE * 9)
            result.slots.append(
                Slot(
                    number=CALENDAR_BASE + number,
                    course=course.name,
                    days=[local.weekday()],
                    on=local.date(),
                    start=local.time(),
                    end=close.time(),
                    code=code,
                    account=access.account,
                )
            )
    result.slots.sort(key=lambda s: (s.on or date.min, s.start))
    return result


def store_reading(store: ScheduleStore, reading: Reading, now: datetime) -> None:
    """Replace the calendar's classes, keeping what the owner said about each."""
    schedule = store.load()
    old = {s.number: s for s in schedule.slots}
    own = [s for s in schedule.slots if s.on is None]
    fresh = [
        s.model_copy(update={"skipped": old[s.number].skipped, "done": old[s.number].done})
        if s.number in old
        else s
        for s in reading.slots
        if not any(s.code == o.code and s.days[0] in o.days for o in own)
    ]
    schedule.slots = [*own, *fresh]
    schedule.refreshed, schedule.warned = now, False
    store.save(schedule)


def refresh(
    access: Access, store: ScheduleStore, courses: Sequence[Course], now: datetime,
    transport: httpx.BaseTransport | None = None,
) -> str:  # fmt: skip
    """Read the calendar if it is time. Returns a problem worth telling the owner, once."""
    seen = store.load().refreshed
    if seen is not None and now - seen < EVERY:
        return ""
    try:
        reading = read(download(access, transport), access, courses, now)
    except ConfigurationError as exc:
        schedule = store.load()
        # The classes already read are still good for a week.
        if schedule.warned or (seen is not None and now - seen < STALE):
            return ""
        schedule.warned = True
        store.save(schedule)
        return str(exc)
    store_reading(store, reading, now)
    return ""
