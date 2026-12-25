import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from ponki_worker.classes.live import Batch, Block, LiveClass
from ponki_worker.classes.notices import notices_prompt, parse_notices, parse_phrases
from ponki_worker.classes.phrases import MAX_PER_COURSE, PhraseStore, pattern, useful
from ponki_worker.classes.transcript import TEACHER, Cue, Transcript

DAY = date(2026, 12, 14)


def lesson(*said):
    cues = [Cue(start=n, end=n, speaker=who, text=text) for n, (who, text) in enumerate(said)]
    at = datetime(2026, 12, 14, 7, 10, tzinfo=ZoneInfo("America/Guatemala"))
    return Transcript(drive_id="live-20261214-0710", title="SO2", recorded_at=at, cues=cues)


CLASS = lesson(
    (TEACHER, "Eso lo ven en su casa, muchá. Va, ¿estamos?"),
    ("Estudiante 1", "se lo mando por correo"),
    *[(TEACHER, "va, ¿estamos claros?")] * 5,
)


def test_only_what_the_teacher_said_and_not_all_the_time():
    proposed = [
        "Lo ven en su casa",
        "lo ven en su CASA",  # the same
        "estamos claros",  # a filler
        "se lo mando por correo",  # a student
        "me traen resuelto",  # never said
        "en su",  # says nothing
        "casa",
        "eso lo ven en su casa mucha va",  # too long
        7,
        "x" * 500,
    ]
    assert useful(proposed, CLASS) == ["lo ven en su casa"]


def test_dates_and_phrases_come_in_one_answer():
    item = {"tipo": "tarea", "que": "Leer", "fecha": "2026-12-16", "cita": "Eso lo ven en su casa"}
    answer = "Claro:\n" + json.dumps({"fechas": [item], "frases": ["ven en su casa"]})
    assert [n.what for n in parse_notices(answer, CLASS, "SO2")[0]] == ["Leer"]
    assert parse_phrases(answer, CLASS) == ["ven en su casa"]
    old = json.dumps([item])  # some models answer with the bare list
    assert len(parse_notices(old, CLASS, "SO2")[0]) == 1
    for odd in (old, "nada", '{"fechas": []}', '{"frases": "x"}', "{"):
        assert parse_phrases(odd, CLASS) == []
    assert '"frases"' in notices_prompt(CLASS)


def test_learned_by_course_and_forgotten_for_good(tmp_path):
    store = PhraseStore(tmp_path)
    recorded = "CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - Sección A - 2026\uff0f12\uff0f14 07:10 CST"
    store.learn(recorded, ["ven en su casa"], DAY)
    store.learn("SISTEMAS OPERATIVOS 2 Sección A", ["ven en su casa"], DAY)  # the same class
    assert store.of("SISTEMAS OPERATIVOS 2 Sección A") == ["ven en su casa"]
    assert "1 clase" in store.command("/frases", html=False)
    store.learn("SISTEMAS OPERATIVOS 2 Sección A", ["ven en su casa"], date(2026, 12, 16))
    assert "2 clases" in store.command("/frases", html=False)
    assert store.of("FISICA BASICA") == []
    assert store.path.stat().st_mode & 0o077 == 0
    assert "ya no avisaré" in store.command("/frases quitar 1", html=True)
    store.learn(recorded, ["ven en su casa"], date(2026, 12, 21))
    assert store.of(recorded) == []
    assert "Usa /frases" in store.command("/frases quitar 9", html=False)


def test_the_most_repeated_stay(tmp_path):
    store = PhraseStore(tmp_path)
    for day in (14, 16):
        store.learn("SO2", ["ven en su casa"], date(2026, 12, day))
    store.learn("SO2", [f"frase numero {n}" for n in range(60)], date(2026, 12, 18))
    assert len(store.of("SO2")) == MAX_PER_COURSE
    assert store.of("SO2")[0] == "ven en su casa"


def news(text, learned=None):
    now = [0.0]
    live = LiveClass(clock=lambda: now[0], learned=learned)
    live.update(Batch(session="s" * 16, blocks=[Block(id=0, speaker="A", text=text)]))
    now[0] = 60
    return len(live.settled_news())


def test_learned_phrases_alert_in_the_next_class():
    said = "Bueno, eso lo ven, en su casa."
    assert news(said) == 0
    assert news(said, pattern(["ven en su casa"])) == 1
    assert pattern([]) is None


@pytest.mark.parametrize(
    ("text", "alerts"),
    [
        ("Para la próxima me traen resueltos los ejercicios 3 y 5", 1),
        ("Investiguen qué es un semáforo", 1),
        ("No se les olvide lo que vimos", 1),
        ("Las tareas y los exámenes suben a la plataforma", 1),
        ("Esto entra en el corto", 1),
        ("Al final del capítulo hay un resumen", 0),
        ("Una tabla de páginas indexa los marcos", 0),
    ],
)
def test_common_ways_of_leaving_work(text, alerts):
    assert news(text) == alerts
