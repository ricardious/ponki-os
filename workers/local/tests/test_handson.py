"""Assignments only the owner can finish: recognised early, reminded often."""

from datetime import UTC, datetime, timedelta

import pytest

from ponki_worker.academic.alerts import AlertState, format_reminders, reminders
from ponki_worker.academic.handson import (
    DOCUMENT,
    MARKED,
    MAX_READS,
    SUBMIT,
    UNREAD,
    HandsOnState,
    HandsOnStore,
    Watch,
    checklist,
    command,
    format_found,
    needs,
    scan,
)
from ponki_worker.academic.sync import Assignment, Course, Snapshot
from ponki_worker.errors import PonkiError

NOW = datetime(2026, 3, 10, 18, tzinfo=UTC)
MVC = (
    "Implementar HU-04 en ASP.NET Core MVC. Proyecto con dotnet new mvc en .NET 10. "
    "Entrega: Enlace al repositorio y un PDF con 3 capturas y la tabla HU, acción, vista."
)
REPORT = (
    "Realizar una investigación técnica sobre integración continua. Incluir un diagrama propio, "
    "una tabla comparativa, un ejemplo YAML que construya una imagen Docker y ejecute pruebas, y "
    "tres riesgos comunes al implementarlo. Entregar un PDF con carátula."
)


def _snapshot(*tasks: Assignment) -> Snapshot:
    return Snapshot(taken_at=NOW, courses=[Course(id=7, name="Curso", assignments=list(tasks))])


def _task(number: int = 1, days: float = 5, **extra) -> Assignment:
    values = {"name": f"Tarea {number}", "status": "new"} | extra
    return Assignment(id=number, due=NOW + timedelta(days=days), **values)


def test_a_project_with_repository_and_screenshots_is_recognised():
    assert needs(MVC) == ["un repositorio", "capturas de pantalla", "un proyecto que funcione"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Suba el código a un repositorio de GitHub", "un repositorio"),
        ("Adjunte una captura de pantalla del resultado", "capturas de pantalla"),
        ("Grabar un breve video explicando la solución", "un video"),
        ("Desarrollar una aplicación web con autenticación", "un proyecto que funcione"),
        ("La calificación presencial será el lunes", "presentarla en persona"),
        ("Ejercicios resueltos a mano y escaneados", "hacerla a mano"),
    ],
)
def test_each_kind_of_own_work(text, expected):
    assert expected in needs(text)


@pytest.mark.parametrize(
    "text",
    [
        REPORT,
        "Explique el patrón repositorio y sus ventajas.",
        "Describa las técnicas de captura de datos y de requisitos.",
        "Observe el video de la clase y redacte un resumen.",
        "Resuelva los ejercicios de paginación.",
    ],
)
def test_ordinary_documents_are_left_alone(text):
    assert needs(text) == []


async def test_each_brief_is_read_once_and_again_when_it_changes():
    reads = []

    async def read(course_id, assignment_id):
        reads.append((course_id, assignment_id))
        return MVC, True

    state = HandsOnState()
    state.watches |= await scan(_snapshot(_task()), state, NOW, read)
    assert "un repositorio" in state.active()[1]
    assert await scan(_snapshot(_task()), state, NOW, read) == {}
    assert reads == [(7, 1)]
    changed = _snapshot(_task(description="Nueva consigna"))
    assert 1 in await scan(changed, state, NOW, read)


async def test_a_brief_that_is_only_an_image_is_not_taken_as_ordinary():
    async def read(_course, _assignment):
        return "", False

    fresh = await scan(_snapshot(_task()), HandsOnState(), NOW, read)
    assert fresh[1].needs == [UNREAD]


async def test_a_failed_read_is_tried_again_and_does_not_stop_the_rest():
    async def read(_course, assignment_id):
        if assignment_id == 1:
            raise PonkiError("down")
        if assignment_id == 2:
            raise KeyError("odd answer")
        return MVC, True

    fresh = await scan(_snapshot(_task(1), _task(2), _task(3)), HandsOnState(), NOW, read)
    assert set(fresh) == {3}


async def test_scan_is_bounded_and_skips_what_is_done():
    async def read(_course, _assignment):
        return REPORT, True

    many = [_task(n, days=n) for n in range(1, 12)]
    done = [_task(50, status="submitted"), _task(51, days=-1)]
    fresh = await scan(_snapshot(*many, *done), HandsOnState(), NOW, read)
    assert set(fresh) == set(range(1, MAX_READS + 1))  # soonest first


def test_own_work_is_reminded_seven_times_and_the_rest_twice():
    snapshot = _snapshot(_task(1, days=4), _task(2, days=4))
    state = AlertState()
    seen: dict[int, list[str]] = {1: [], 2: []}
    for step in range(4 * 48):
        now = NOW + timedelta(minutes=30 * step)
        for key, item in reminders(snapshot, state, now, hands_on={1}):
            state.reminded[key] = now
            seen[item.id].append(key.rsplit(":", 1)[1])
    assert seen[1] == ["3 días", "2 días", "24 h", "12 h", "6 h", "3 h", "1 h"]
    assert seen[2] == ["24 h", "3 h"]


def test_submitted_work_is_not_reminded():
    snapshot = _snapshot(_task(1, days=0.5, status="submitted"))
    assert reminders(snapshot, AlertState(), NOW, hands_on={1}) == []


def test_messages_say_what_is_needed_and_escape_it():
    snapshot = _snapshot(_task(name="<b>Raro</b>"))
    fresh = {1: Watch(digest="x", needs=["un repositorio"])}
    text = format_found(snapshot, fresh, NOW, html=True)
    assert "un repositorio" in text
    assert "<b>&lt;b&gt;Raro&lt;/b&gt;</b>" in text
    assert "/silenciar 1" in text
    assert format_found(snapshot, {1: Watch(digest="x")}, NOW) is None
    due = reminders(snapshot, AlertState(), NOW + timedelta(days=4.8), hands_on={1})
    message = format_reminders([(due[0][1], True)], NOW, hands_on={1: ["un repositorio"]})
    assert "La haces tú · un repositorio" in message


def test_owner_can_add_and_silence(tmp_path):
    store, snapshot = HandsOnStore(tmp_path), _snapshot(_task())

    def send(text):
        return command(store, snapshot, text, NOW, html=False)

    assert "Ninguna" in send("/alertas")
    assert "3 días" in send("/alertar 1")
    assert store.load().active() == {1: [MARKED]}
    assert "Tarea 1" in send("/alertas")
    assert "avisos normales" in send("/silenciar 1")
    assert store.load().active() == {}
    for bad in ("/alertar", "/alertar 99", "/alertar x"):
        assert "Usa" in send(bad)


async def test_scan_keeps_what_the_owner_chose():
    async def read(_course, _assignment):
        return MVC, True

    state = HandsOnState(
        watches={1: Watch(digest="", needs=[MARKED]), 2: Watch(digest="", silenced=True)}
    )
    fresh = await scan(_snapshot(_task(1), _task(2)), state, NOW, read)
    assert fresh[1].needs[0] == MARKED
    assert fresh[2].silenced


# ---------------------------------------------------------------- parts


async def _mvc_store(tmp_path):
    async def read(_course, _assignment):
        return MVC, True

    store = HandsOnStore(tmp_path)
    fresh = await scan(_snapshot(_task()), HandsOnState(), NOW, read)
    store.save(HandsOnState(watches=fresh))
    return store


async def test_reminders_name_only_what_is_missing(tmp_path):
    store, snapshot = await _mvc_store(tmp_path), _snapshot(_task())

    def send(text):
        return checklist(store, snapshot, text, NOW)

    first = send("/partes 1")
    assert first.text.count("⬜") == 4
    assert "/hacer 1" in first.text  # the document is the part PonkiOS can write
    assert first.reply_markup["inline_keyboard"][0][0]["callback_data"] == "part:1 1"
    assert "✅ 1. un repositorio" in send("/partes 1 1").text
    assert store.load().active()[1] == [
        "capturas de pantalla",
        "un proyecto que funcione",
        DOCUMENT,
    ]
    assert "⬜ 1." in send("/partes 1 1").text  # pressing again undoes it
    send("/partes 1 hablar con   mi grupo")
    assert "5. hablar con mi grupo" in send("/partes 1").text
    for number in range(1, 6):
        done = send(f"/partes 1 {number}")
    assert "Falta entregarlo en UEDi" in done.text
    assert store.load().active()[1] == [SUBMIT]  # still reminded until UEDi shows it


async def test_parts_survive_a_changed_brief(tmp_path):
    store = await _mvc_store(tmp_path)
    checklist(store, _snapshot(_task()), "/partes 1 1", NOW)
    checklist(store, _snapshot(_task()), "/partes 1 <b>ensayar</b>", NOW)

    async def read(_course, _assignment):
        return MVC, True

    changed = _snapshot(_task(description="Nueva"))
    fresh = await scan(changed, store.load(), NOW, read)
    assert fresh[1].done == ["un repositorio"]
    assert fresh[1].own == ["<b>ensayar</b>"]
    assert "&lt;b&gt;ensayar" in checklist(store, changed, "/partes 1", NOW).text


def test_parts_of_an_ordinary_assignment_make_it_yours(tmp_path):
    store, snapshot = HandsOnStore(tmp_path), _snapshot(_task())
    assert "Aún no tiene partes" in checklist(store, snapshot, "/partes 1", NOW).text
    checklist(store, snapshot, "/partes 1 maqueta", NOW)
    assert store.load().active() == {1: ["maqueta"]}
    for bad in ("/partes", "/partes 99", "/partes x"):
        assert "Usa" in checklist(store, snapshot, bad, NOW).text
    assert "no existe" in checklist(store, snapshot, "/partes 1 9", NOW).text
    assert "Ya está" in checklist(store, snapshot, "/partes 1 maqueta", NOW).text
