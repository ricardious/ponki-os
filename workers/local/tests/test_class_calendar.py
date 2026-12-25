from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr

from ponki_worker.academic.sync import Course
from ponki_worker.classes.calendar import (
    Access,
    AccessStore,
    download,
    read,
    refresh,
    store_reading,
)
from ponki_worker.classes.schedule import ScheduleStore, command
from ponki_worker.classes.transcript import repair
from ponki_worker.errors import ConfigurationError

GT = ZoneInfo("America/Guatemala")
NOW = datetime(2026, 12, 14, 6, tzinfo=GT)  # a Monday
URL = "https://calendar.google.com/calendar/ical/student%40example.edu/private-abc123/basic.ics"
ACCESS = Access(url=SecretStr(URL))
COURSES = [Course(id=7, name="SISTEMAS OPERATIVOS 2 Sección A")]
TITLE = "0285 - CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A"
MEET = "X-GOOGLE-CONFERENCE:https://meet.google.com/abc-defg-hij"


def event(*lines, title=TITLE, start="20261130T071000", end="20261130T085000", uid="u1", meet=MEET):
    zone = "TZID=America/Guatemala"
    body = [
        f"UID:{uid}", f"SUMMARY:{title}", f"DTSTART;{zone}:{start}", f"DTEND;{zone}:{end}",
        meet, *lines,
    ]  # fmt: skip
    return "\r\n".join(["BEGIN:VEVENT", *body, "END:VEVENT"])


def calendar(*items):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", *items, "END:VCALENDAR", ""])


def days(*items, now=NOW):
    return [(s.on.day, s.start.hour) for s in read(calendar(*items), ACCESS, COURSES, now).slots]


def test_weekly_class():
    text = calendar(event("RRULE:FREQ=WEEKLY;UNTIL=20270101T055959Z;BYDAY=MO,WE"))
    first, second, third = read(text, ACCESS, COURSES, NOW).slots
    assert (first.on, first.start, first.end) == (date(2026, 12, 14), time(7, 10), time(8, 50))
    assert (first.code, first.course) == ("abc-defg-hij", COURSES[0].name)
    assert [second.on.day, third.on.day] == [16, 21]


@pytest.mark.parametrize(
    ("rule", "expected"),
    [
        ("FREQ=WEEKLY", [(14, 7), (21, 7)]),
        ("FREQ=WEEKLY;INTERVAL=2", [(14, 7)]),
        ("FREQ=WEEKLY;COUNT=3", [(14, 7)]),
        ("FREQ=WEEKLY;COUNT=2", []),
        ("FREQ=WEEKLY;UNTIL=20261213", []),
        ("FREQ=WEEKLY;UNTIL=20261214", [(14, 7)]),
        ("FREQ=DAILY;INTERVAL=7", [(14, 7), (21, 7)]),
        ("FREQ=MONTHLY", []),
        ("FREQ=WEEKLY;INTERVAL=x", []),
    ],
)
def test_rules(rule, expected):
    assert days(event(f"RRULE:{rule}")) == expected


def test_cancelled_and_moved_classes():
    rule = "RRULE:FREQ=WEEKLY;BYDAY=MO,WE"
    holiday = "EXDATE;TZID=America/Guatemala:20261214T071000"
    assert days(event(rule, holiday)) == [(16, 7), (21, 7)]
    original = "RECURRENCE-ID;TZID=America/Guatemala:20261216T071000"
    moved = event(original, start="20261217T140000", end="20261217T154000")
    assert days(event(rule), moved) == [(14, 7), (17, 14), (21, 7)]
    assert days(event(rule), event(original, "STATUS:CANCELLED")) == [(14, 7), (21, 7)]


def test_only_accepted_classes_of_active_courses():
    guest = 'ATTENDEE;CN="a:b;c";PARTSTAT={}:mailto:{}'
    once = {"start": "20261214T071000", "end": "20261214T085000"}
    assert days(event(guest.format("DECLINED", "student@example.edu"), **once)) == []
    assert days(event(guest.format("DECLINED", "other@example.edu"), **once)) == [(14, 7)]
    assert days(event(**once, meet="LOCATION:Salón 101")) == []
    assert days(event(**once, title=TITLE.replace("Sección A", "Sección B"))) == []
    reading = read(calendar(event(**once, title="Cumpleaños")), ACCESS, COURSES, NOW)
    assert (reading.slots, reading.others) == ([], {"Cumpleaños"})


def test_other_formats():
    link = "DESCRIPTION:Entra en https://meet.google.com/abc-defg-hij\\nGracias"
    utc = calendar(event(meet=link)).replace(
        "DTSTART;TZID=America/Guatemala:20261130T071000", "DTSTART:20261214T131000Z"
    ).replace("DTEND;TZID=America/Guatemala:20261130T085000", "DTEND:20261214T145000Z")  # fmt: skip
    slot = read(utc, ACCESS, COURSES, NOW).slots[0]
    assert (slot.start, slot.end) == (time(7, 10), time(8, 50))
    folded = calendar(event("RRULE:FREQ=WEEKLY")).replace("OPERATIVOS", "OPERA\r\n TIVOS")
    assert len(read(folded, ACCESS, COURSES, NOW).slots) == 2
    alarm = "BEGIN:VALARM\r\nSUMMARY:x\r\nEND:VALARM"
    assert days(event(alarm, "RRULE:FREQ=WEEKLY")) == [(14, 7), (21, 7)]
    assert days("BEGIN:VEVENT\r\nbasura\r\nDTSTART:x\r\nEND:VEVENT") == []


@pytest.mark.parametrize(
    ("broken", "right"),
    [
        ("SecciÃ³n N", "Sección N"),
        ("DISEÃ\u2018O", "DISEÑO"),
        ("DISEÃ\x91O", "DISEÑO"),
        ("DISE\\O", "DISEÑO"),
        ("Año, Ñandú y Sección", "Año, Ñandú y Sección"),
        ("Clase \u2013 «repaso» 😀", "Clase \u2013 «repaso» 😀"),
        ("a \\ b", "a \\ b"),
    ],
)
def test_broken_accents_are_repaired(broken, right):
    assert repair(broken) == right


@pytest.mark.parametrize("course", ["DISEÑO DE COSAS 1 Sección N", "DISE\\O DE COSAS 1 Sección N"])
def test_a_class_with_a_broken_title_is_recognised(course):
    once = {"start": "20261214T071000", "end": "20261214T085000"}
    courses = [Course(id=9, name=course)]
    for kind in ("CLASE MAGISTRAL", "LABORATORIO"):
        for enye in ("\\", "\\\\"):  # as it is, and escaped the way iCal asks
            title = f"{kind} DISE{enye}O DE COSAS 1 - SecciÃ³n "
            mine = read(calendar(event(**once, title=title + "N")), ACCESS, courses, NOW)
            assert [s.course for s in mine.slots] == [course]
            other = read(calendar(event(**once, title=title + "B")), ACCESS, courses, NOW)
            assert other.slots == []


def test_address_is_private_and_checked(tmp_path):
    store = AccessStore(tmp_path)
    assert store.load() is None
    for bad in (
        "https://evil.example/basic.ics",
        "https://calendar.google.com/calendar/ical/a%40b.c/public/basic.ics",
        URL.replace("https", "http"),
    ):
        with pytest.raises(ConfigurationError) as error:
            store.save(Access(url=SecretStr(bad)))
        assert bad not in str(error.value)
    store.save(Access(url=SecretStr(URL), account="1"))
    assert store.path.stat().st_mode & 0o077 == 0
    saved = store.load()
    assert (saved.url.get_secret_value(), saved.account) == (URL, "1")
    assert "abc123" not in repr(saved)
    store.path.chmod(0o644)
    with pytest.raises(ConfigurationError, match="private"):
        store.load()


def test_errors_never_show_the_address():
    def fail(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    for handler in (fail, lambda _: httpx.Response(302, headers={"location": "https://x.example"}),
                    lambda _: httpx.Response(200, text="<html>")):  # fmt: skip
        with pytest.raises(ConfigurationError) as error:
            download(ACCESS, httpx.MockTransport(handler))
        assert "abc123" not in str(error.value)
        assert error.value.__cause__ is None


def test_reading_again_keeps_the_owners_choice(tmp_path):
    store = ScheduleStore(tmp_path)
    link = "https://meet.google.com/zzz-zzzz-zzz"
    command(store, COURSES, f"/horario 7 vie 10:00-11:00 {link}", html=False)
    answers = [calendar(event("RRULE:FREQ=WEEKLY"))]
    asked = []

    def answer(request):
        asked.append(request)
        return httpx.Response(200, text=answers[0]) if answers[0] else httpx.Response(404)

    def again(when):
        return refresh(ACCESS, store, COURSES, when, httpx.MockTransport(answer))

    assert again(NOW) == ""
    slot = store.load().due(NOW + timedelta(hours=1, minutes=10))
    store.mark(slot.number, skipped=NOW.date())
    assert again(NOW + timedelta(minutes=5)) == ""
    assert len(asked) == 1
    again(NOW + timedelta(minutes=40))
    assert len(asked) == 2
    schedule = store.load()
    assert schedule.due(NOW + timedelta(hours=1, minutes=10)) is None
    assert [s.on for s in schedule.slots] == [None, date(2026, 12, 14), date(2026, 12, 21)]
    answers[0] = ""  # Google fails: the last reading still works
    assert again(NOW + timedelta(hours=3)) == ""
    assert "404" in again(NOW + timedelta(days=2))
    assert again(NOW + timedelta(days=2, hours=1)) == ""  # told once
    assert store.load().due(NOW + timedelta(days=7, hours=2)) is not None


def test_a_class_added_by_hand_is_not_repeated(tmp_path):
    store = ScheduleStore(tmp_path)
    link = "https://meet.google.com/abc-defg-hij"
    command(store, COURSES, f"/horario 7 lun 07:10-08:50 {link}", html=False)
    reading = read(calendar(event("RRULE:FREQ=WEEKLY")), ACCESS, COURSES, NOW)
    store_reading(store, reading, datetime.now(UTC))
    assert [s.on for s in store.load().slots] == [None]
    assert "calendario" in command(store, COURSES, "/horario quitar 100001", html=False).text
