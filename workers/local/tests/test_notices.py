import json
from datetime import UTC, datetime, timedelta

import pytest
from workers.local.tests.test_alerts import snapshot

from ponki_worker.academic.alerts import AlertState, format_reminders, format_summary, reminders
from ponki_worker.bot import academic_context
from ponki_worker.classes.notices import (
    LOCAL,
    Notice,
    NoticeStore,
    course_of,
    describe,
    format_detected,
    notices_prompt,
    parse_notices,
)
from ponki_worker.classes.transcript import TEACHER, Cue, Transcript
from ponki_worker.errors import ConfigurationError

CLASS_AT = datetime(2026, 12, 3, 8, 50, tzinfo=LOCAL)  # a Thursday
TRANSCRIPT = Transcript(
    drive_id="abcDEF1234567890xyz",
    title="CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A - 2026\uff0f12\uff0f03 08:50 CST",
    recorded_at=CLASS_AT,
    cues=[
        Cue(start=60, end=70, speaker=TEACHER, text="Hoy vemos paginación de dos niveles."),
        Cue(
            start=5400,
            end=5410,
            speaker=TEACHER,
            text="Recuerden que el primer parcial es el próximo jueves a las 7 de la mañana, "
            "y la hoja de trabajo 3 se entrega el lunes por UEDi.",
        ),
    ],
)


def answer(*items: dict) -> str:
    return "Aquí está:\n" + json.dumps(list(items), ensure_ascii=False)


PARCIAL = {
    "tipo": "examen",
    "que": "Primer parcial",
    "fecha": "2026-12-10",
    "hora": "07:00",
    "minuto": 90,
    "cita": "el primer parcial es el próximo jueves a las 7 de la mañana",
}
HOJA = {
    "tipo": "entrega",
    "que": "Hoja de trabajo 3",
    "fecha": "2026-12-07",
    "hora": None,
    "minuto": 90,
    "cita": "la hoja de trabajo 3 se entrega el lunes",
}


def test_course_name_from_the_title():
    assert course_of(TRANSCRIPT.title) == "SISTEMAS OPERATIVOS 2 - Sección A"
    assert course_of("SO2") == "SO2"


def test_prompt_has_the_class_date_and_a_calendar():
    prompt = notices_prompt(TRANSCRIPT)
    assert "La clase fue el jueves 2026-12-03" in prompt
    assert "lunes 2026-12-07" in prompt
    assert "[min 90] Catedrático: Recuerden" in prompt


def test_kept_only_with_a_real_quote_and_a_plausible_date():
    invented = PARCIAL | {"que": "Examen final", "cita": "el examen final será en enero sin falta"}
    past = HOJA | {"que": "Algo pasado", "fecha": "2026-11-01"}
    found, dropped = parse_notices(
        answer(PARCIAL, HOJA, invented, past, {"tipo": "fiesta"}), TRANSCRIPT, "SO2"
    )
    assert [n.what for n in found] == ["Primer parcial", "Hoja de trabajo 3"]
    assert found[0].when == datetime(2026, 12, 10, 7, 0, tzinfo=LOCAL)
    assert found[0].timed
    assert not found[1].timed
    assert found[1].when.hour == 8  # untimed: reminded as 08:00
    assert len(dropped) == 3
    assert any("quote not found" in d for d in dropped)
    assert any("out of range" in d for d in dropped)


def test_an_answer_without_json_is_an_error():
    with pytest.raises(ConfigurationError, match="JSON"):
        parse_notices("No hubo fechas.", TRANSCRIPT, "SO2")
    assert parse_notices("[]", TRANSCRIPT, "SO2") == ([], [])


def test_a_class_without_date_cannot_place_dates():
    with pytest.raises(ConfigurationError, match="no date"):
        notices_prompt(TRANSCRIPT.model_copy(update={"recorded_at": None}))


def test_store_numbers_dedupes_and_forgets(tmp_path):
    store = NoticeStore(tmp_path)
    found, _ = parse_notices(answer(PARCIAL, HOJA), TRANSCRIPT, "SO2")
    assert [n.number for n in store.add(found)] == [1, 2]
    # The same exam heard again (e.g. live, then from the recording): updated, not added.
    live = TRANSCRIPT.model_copy(update={"drive_id": "live-20261203-0850"})
    again, _ = parse_notices(answer(PARCIAL | {"que": "Parcial 1"}), live, "SO2")
    assert store.add(again) == []
    assert [(n.number, n.what) for n in store.all()] == [(2, "Hoja de trabajo 3"), (1, "Parcial 1")]
    assert (tmp_path / "classes" / "notices.json").stat().st_mode & 0o077 == 0
    assert store.forget(2).what == "Hoja de trabajo 3"
    assert store.forget(2) is None
    assert [n.number for n in store.all()] == [1]
    assert store.add(found)[0].number == 3  # numbers are never reused


def notice(when: datetime, *, timed: bool = True, number: int = 1) -> Notice:
    return Notice(
        number=number,
        id=f"n{number}",
        course="SO2",
        kind="examen",
        what="Primer parcial",
        when=when,
        timed=timed,
        source="live-20261203-0850",
        minute=90,
        quote="el primer parcial es el próximo jueves",
    )


def test_class_dates_join_reminders_and_summary():
    now = datetime.now(UTC).replace(microsecond=0)
    soon = notice(now + timedelta(hours=2))
    due = reminders(snapshot(), AlertState(), now, [soon])
    item = next(i for _, i in due if i.kind == "class")
    assert item.label == "Anunciado en clase"
    assert any(k.startswith("class:1:") for k, _ in due)
    text = format_reminders([(item, None)], now)
    assert "Primer parcial (anunciado en clase)" in text
    assert "no pude confirmar" not in text.lower()
    later = notice(now + timedelta(days=3), timed=False, number=2)
    summary = format_summary(snapshot(), now, notices=[soon, later])
    assert "Sin hora Primer parcial (anunciado en clase)" in summary
    assert "Sin hora" not in format_summary(snapshot(), now)


def test_bot_context_lists_class_dates():
    now = datetime.now(UTC)
    item = notice(now + timedelta(days=2))
    context = academic_context(snapshot(), now, grades=False, notices=[item])
    assert "Fechas anunciadas en clase" in context
    assert describe(item) in context
    assert "Fechas anunciadas" in academic_context(None, now, grades=False, notices=[item])
    assert "Fechas anunciadas" not in academic_context(snapshot(), now, grades=False)


def test_format_detected_notices_escapes_html():
    now = datetime.now(UTC).replace(microsecond=0)
    item = notice(now + timedelta(days=2)).model_copy(
        update={"what": "Parcial <1> & Lab", "course": "SISTEMAS OPERATIVOS 2 Sección A"}
    )
    rendered = format_detected([item], 1, html=True)
    assert "<b>Fechas detectadas en clase</b> <i>(1 nueva)</i>" in rendered
    assert "Parcial &lt;1&gt; &amp; Lab" in rendered
    assert "Sistemas Operativos 2 · #1" in rendered
    assert "<code>ponki classes forget N</code>" in rendered
    plain_rendered = format_detected([item], 2, html=False)
    assert "<b>" not in plain_rendered
    assert "(2 nuevas)" in plain_rendered
