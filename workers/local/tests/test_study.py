"""Spaced repetition, mastery and mock exams from the owner's own questions (ADR-0031)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from ponki_contracts.quizzes import (
    ContentBlock,
    EvaluationStatus,
    ExecutionStatus,
    QuestionOption,
    QuestionStatus,
    QuestionType,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)
from ponki_worker.academic.sync import Course, Event, Snapshot
from ponki_worker.notes.draft import Draft, Question
from ponki_worker.notes.pdf import Document
from ponki_worker.notes.vault import NoteCourse, NotesStore, write_notes
from ponki_worker.quizzes.autoquiz import AutoQuizRecord, AutoQuizState, AutoQuizStore
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.study import (
    AGAIN,
    GOOD,
    HARD,
    NEW_PER_DAY,
    StudyChat,
    collect,
    exam_dates,
    schedule,
    summary_line,
)

NOW = datetime(2026, 3, 10, 18, tzinfo=UTC)
TODAY = date(2026, 3, 10)
COURSE = "Bases de Datos 1"


def _sheet(vault, course, *questions, name="Hoja"):
    folder = vault / "Universidad" / course / "Preguntas"
    folder.mkdir(parents=True, exist_ok=True)
    body = "\n\n".join(
        f"> [!question]- {q}\n> {a}\n>\n> [[Fuente]], p. 2\n>\n> Concepto: [[BD1 - {t}|{t}]]"
        for q, a, t in questions
    )
    (folder / f"{name}.md").write_text(f"---\ntipo: preguntas\n---\n\n# Hoja\n\n{body}\n")


@pytest.fixture
def world(tmp_path):
    notes = NotesStore(tmp_path / "config", tmp_path / "data")
    vault = tmp_path / "vault"
    vault.mkdir()
    notes.configure(vault)
    return tmp_path / "data", notes, vault


def _snapshot(*events: Event) -> Snapshot:
    return Snapshot(taken_at=NOW, courses=[Course(id=7, name=COURSE)], events=list(events))


def _exam(days: float, name="Primer parcial") -> Event:
    return Event(id=1, name=name, course=COURSE, module="quiz", when=NOW + timedelta(days=days))


class Phone:
    """Press the buttons the bot shows."""

    def __init__(self, data_dir, notes, snapshot=None):
        self.now = NOW
        self.chat = StudyChat(data_dir, notes, lambda: self.now)
        self.snapshot = snapshot or _snapshot()

    def send(self, text):
        self.reply = self.chat.command(text, self.snapshot, [])
        return self.reply.text

    def press(self, label):
        rows = (self.reply.reply_markup or {})["inline_keyboard"]
        data = next(b["callback_data"] for row in rows for b in row if label in b["text"])
        assert len(data.encode()) <= 64  # Telegram's limit
        self.reply = self.chat.click(data.removeprefix("study:"), self.snapshot, [])
        return self.reply.text


# ---------------------------------------------------------------- cards


def text(value):
    return [ContentBlock(type="text", value=value)]


def test_the_sheets_ponki_writes_become_cards(world):
    data, notes, _ = world
    fields = {"text": "Cada campo es atómico.", "quote": "atómico", "page": 1}
    question = Question(question="¿Qué exige 1FN?", concept="Normalización", **fields)
    draft = Draft(questions=[question])
    document = Document("t.pdf", "a" * 64, ("x",))
    write_notes(notes, NoteCourse(7, COURSE + " Sección A"), document, draft, "Mapa")
    (card,) = collect(data, notes)
    assert (card.course, card.topic) == (COURSE, "Normalización")
    assert card.question == "¿Qué exige 1FN?"
    assert card.answer.startswith("Cada campo es atómico.")
    assert "[[" not in card.answer


def test_only_quiz_answers_confirmed_by_uedi_are_studied(world):
    data, notes, _ = world
    record = AutoQuizRecord(
        cmid=88,
        quiz_instance_id=1,
        course_id=7,
        course=COURSE,
        name="Corto 1",
        code="c",
        trigger_reason="manual",
        timeclose=NOW,
        fallback_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )
    AutoQuizStore(data).save(AutoQuizState(quizzes={"88": record}))
    store = LocalQuizStore(data)
    store.save_run(
        run_id="r1",
        target_slug="uedi",
        quiz_id="88",
        mode="direct",
        engine="rest",
        provider="codex",
        model="m",
        config={},
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=EvaluationStatus.GRADED,
    )
    for n, correct in enumerate([True, False, None]):
        store.save_question(
            "r1",
            QuizQuestionRecord(
                question_id=f"q{n}",
                question_key=f"question{n}",
                question_index=n,
                question_type=QuestionType.SINGLE_CHOICE,
                content=text(f"Pregunta {n}"),
                options=[
                    QuestionOption(id=0, option_key="option-0", content=text("Mala")),
                    QuestionOption(id=1, option_key="option-1", content=text("Buena")),
                ],
            ),
        )
        store.save_result(
            "r1",
            QuizQuestionResultIn(
                question_id=f"q{n}",
                question_key=f"question{n}",
                question_index=n,
                question_type=QuestionType.SINGLE_CHOICE,
                provider="codex",
                model="m",
                selected=[1],
                correct=correct,
                extraction_ms=0,
                inference_ms=0,
                submission_ms=0,
                total_ms=0,
                status=QuestionStatus.ANSWERED,
            ),
        )
    (card,) = collect(data, notes)
    assert "Pregunta 0" in card.question
    assert "1. Mala" in card.question
    assert card.answer == "2. Buena"


def test_a_damaged_source_does_not_hide_the_rest(world):
    data, notes, vault = world
    _sheet(vault, COURSE, ("¿Q?", "A", "T"))
    broken = data / "academic" / "auto_submit" / "state.json"
    broken.parent.mkdir(parents=True)
    broken.write_text("{")
    assert len(collect(data, notes)) == 1


# ---------------------------------------------------------------- scheduling


def test_intervals_grow_and_a_lapse_starts_again():
    progress, waits = None, []
    day = TODAY
    for _ in range(5):
        progress = schedule(progress, GOOD, day, None)
        waits.append((progress.due - day).days)
        day = progress.due
    assert waits == [1, 3, 7, 16, 37]
    hard = schedule(progress, HARD, day, None)
    assert waits[-1] <= (hard.due - day).days < waits[-1] * 2
    lapse = schedule(progress, AGAIN, day, None)
    assert ((lapse.due - day).days, lapse.lapses) == (1, 1)


@pytest.mark.parametrize("days", [1, 2, 5, 10, 30])
def test_a_review_never_waits_until_after_the_exam(days):
    known = None
    for _ in range(5):
        known = schedule(known, GOOD, TODAY, None)
    exam = TODAY + timedelta(days=days)
    assert TODAY < schedule(known, GOOD, TODAY, exam).due <= exam


def test_exam_dates_ignore_assignments_and_other_activities():
    forum = Event(id=2, name="Foro", course=COURSE, module="forum", when=NOW + timedelta(days=1))
    assert exam_dates(_snapshot(_exam(3), forum), [], NOW) == [(COURSE, date(2026, 3, 13))]
    assert exam_dates(None, [], NOW) == []


# ---------------------------------------------------------------- sessions


def test_a_review_hides_the_answer_and_repeats_what_was_missed(world):
    data, notes, vault = world
    _sheet(vault, COURSE, ("¿Una?", "Respuesta <1>", "Tema A"), ("¿Dos?", "Respuesta 2", "Tema B"))
    phone = Phone(data, notes)
    first = phone.send("/repaso")
    assert "¿Una?" in first
    assert "Respuesta" not in first
    assert "Respuesta &lt;1&gt;" in phone.press("Ver")
    assert "¿Dos?" in phone.press("No la sabía")
    phone.press("Ver")
    assert "¿Una?" in phone.press("Bien")  # the missed one comes back before the end
    phone.press("Ver")
    done = phone.press("Bien")
    assert "1/2" in done
    assert "Tema A" in done
    assert "Tema B" not in done
    assert "Nada que repasar" in phone.send("/repaso")
    phone.now += timedelta(days=1)
    assert "1/2" in phone.send("/repaso")


def test_old_buttons_never_grade_another_question(world):
    data, notes, vault = world
    _sheet(vault, COURSE, ("¿Una?", "R1", "A"), ("¿Dos?", "R2", "B"))
    phone = Phone(data, notes)
    phone.send("/repaso")
    phone.press("Ver")
    old = phone.reply
    phone.press("Bien")
    phone.reply = old
    assert "ya pasó" in phone.press("Bien")
    assert len(phone.chat.store.load().progress) == 1
    for forged in ("grade:x:2", "grade::", "nada", "show"):
        phone.chat.click(forged, phone.snapshot, [])
    assert len(phone.chat.store.load().progress) == 1


def test_new_questions_are_rationed_and_the_nearest_exam_goes_first(world):
    data, notes, vault = world
    _sheet(vault, "Arte", *[(f"¿Arte {n}?", "R", "A") for n in range(20)])
    _sheet(vault, COURSE, ("¿Llave primaria?", "R", "Llaves"))
    phone = Phone(data, notes, _snapshot(_exam(4)))
    text = phone.send("/repaso")
    assert f"1/{NEW_PER_DAY}" in text
    assert "¿Llave primaria?" in text


def test_a_mock_exam_shows_answers_only_at_the_end(world):
    data, notes, vault = world
    _sheet(vault, COURSE, *[(f"¿P{n}?", f"R{n}", f"Tema {n % 3}") for n in range(9)])
    phone = Phone(data, notes)
    text = phone.send("/simulacro bases de datos 3")
    assert "1/3" in text
    assert "papel" in text
    for _ in range(3):
        assert "Respuesta" not in phone.reply.text
        text = phone.press("Siguiente")
    assert "1/3" in text  # now it is graded, one by one
    phone.now += timedelta(minutes=9)
    for _ in range(3):
        assert "Respuesta" in phone.press("Ver")
        text = phone.press("Costó")
    assert "0/3" in text
    assert "9 min" in text
    assert text.count("• Tema") == 3  # three questions, three different topics


def test_mastery_and_the_daily_line(world):
    data, notes, vault = world
    _sheet(vault, COURSE, ("¿Una?", "R", "Tema A"), ("¿Dos?", "R", "Tema B"))
    snapshot = _snapshot(_exam(3))
    phone = Phone(data, notes, snapshot)
    line = summary_line(data, notes, snapshot, [], NOW)
    assert "2 para repasar" in line
    assert "en 3 días: dominio 0%" in line
    assert "evaluación el 13/03" in phone.send("/dominio")
    assert "🔴 0% Tema A (1)" in phone.reply.text
    assert "No tengo preguntas" in phone.send("/repaso química")
    assert summary_line(data / "none", None, snapshot, [], NOW) == ""


def test_a_question_deleted_during_the_session_is_skipped(world):
    data, notes, vault = world
    _sheet(vault, COURSE, ("¿Una?", "R", "A"), ("¿Dos?", "R", "B"), ("¿Tres?", "R", "C"))
    phone = Phone(data, notes)
    phone.send("/repaso")
    phone.press("Ver")
    _sheet(vault, COURSE, ("¿Una?", "R", "A"), ("¿Tres?", "R", "C"))
    assert "¿Tres?" in phone.press("Bien")


def test_without_questions_it_explains_where_they_come_from(world):
    data, notes, _ = world
    assert "Obsidian" in Phone(data, notes).send("/repaso")
