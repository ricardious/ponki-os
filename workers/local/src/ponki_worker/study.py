"""Study for exams: spaced repetition, mastery per topic and mock exams (ADR-0031).

No AI and no new questions: cards come from the owner's question notes, from quiz answers UEDi
marked correct, and from the self-checks of drafts. Only the progress is stored; the text is read
again each time, so correcting a note corrects its card.
"""

import hashlib
import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ValidationError

from ponki_worker.academic.alerts import (
    LOCAL,
    _exam_subtype,
    _same_course,
    _tokens_and_numbers,
    fold_ascii,
    pending,
)
from ponki_worker.academic.autosubmit import AutoDraftStore
from ponki_worker.academic.session import write_private
from ponki_worker.academic.sync import Snapshot
from ponki_worker.classes.notices import Notice
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.notes.knowledge import _safe_read
from ponki_worker.notes.vault import ROOT, NoteCourse, NotesStore, key
from ponki_worker.quizzes.autoquiz import AutoQuizStore
from ponki_worker.quizzes.practice import (
    QuizPracticeService,
    _blocks_plain_text,
    _format_reference_display,
)
from ponki_worker.quizzes.telegram_control import TelegramReply
from ponki_worker.telegram import Fmt, clean_course_name

COMMANDS = {"/repaso", "/simulacro", "/dominio"}
NEW_PER_DAY = 10
SESSION_CARDS = 20
EXAM_AHEAD = timedelta(days=45)
SOON = timedelta(days=7)
MASTERED_DAYS = 21
MAX_EXAM = 30
MINUTES_PER_QUESTION = 3
WEAK = 0.5

AGAIN, HARD, GOOD = 0, 1, 2


# ---------------------------------------------------------------- cards


@dataclass(frozen=True, slots=True)
class Card:
    id: str
    course: str
    topic: str
    question: str
    answer: str
    source: str


def _course(name: str) -> str:
    return NoteCourse(0, clean_course_name(name)).folder


def _card(course: str, topic: str, question: str, answer: str, source: str) -> Card:
    digest = hashlib.sha256(f"{key(course)}\n{key(question)}".encode()).hexdigest()[:12]
    return Card(digest, course, topic or "Sin tema", question.strip(), answer.strip(), source)


_QUESTION = re.compile(r"^>\s*\[!question\][-+]?\s*(.+)$", re.I)
_TOPIC = re.compile(r"^Concepto:\s*(.+)$")
_LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def _from_notes(vault: Path) -> Iterable[Card]:
    """Sheets written by ``notes/vault.py``, and any the owner writes with the same callouts."""
    for path in sorted((vault / ROOT).glob("*/Preguntas/*.md")):
        text = _safe_read(vault, path)
        if text is None:
            continue
        question, topic, body = "", "", []
        for raw in [*text.splitlines(), ""]:
            if match := _QUESTION.match(raw):
                question, topic, body = match[1], "", []
            elif question and raw.startswith(">"):
                content = raw[1:].strip()
                if found := _TOPIC.match(content):
                    topic = _LINK.sub(lambda m: m[2] or m[1], found[1]).strip()
                else:
                    body.append(_LINK.sub(lambda m: m[2] or m[1], content))
            elif question:
                answer = "\n".join(body).strip()
                if answer:
                    yield _card(_course(path.parts[-3]), topic, question, answer, path.stem)
                question = ""


def _from_quizzes(data_dir: Path) -> Iterable[Card]:
    """Only answers UEDi marked correct: studying a wrong one would be worse than nothing."""
    service = QuizPracticeService(data_dir)
    known = AutoQuizStore(data_dir).load().quizzes
    store = service._quiz_store()
    if store is None:
        return
    for run, questions in service._eligible_runs():
        quiz = known.get(str(run["quiz_id"]))
        if quiz is None:
            continue  # the course is unknown
        results = {r.question_id: r for r in store.load_results(str(run["run_id"]))}
        for question in questions:
            result = results.get(question.question_id)
            blocks = [*question.content, *(b for o in question.options for b in o.content)]
            if result is None or not result.correct or any(b.type == "image" for b in blocks):
                continue
            options = [
                f"{n}. {_blocks_plain_text(o.content)}" for n, o in enumerate(question.options, 1)
            ]
            text = "\n".join([_blocks_plain_text(question.content), *options])
            answer = _format_reference_display(question, result)
            yield _card(_course(quiz.course), quiz.name, text, answer, quiz.name)


def _from_drafts(data_dir: Path) -> Iterable[Card]:
    for draft in AutoDraftStore(data_dir).load().drafts.values():
        for check in draft.self_check:
            yield _card(_course(draft.course), draft.name, check.question, check.answer, draft.name)


def collect(data_dir: Path, notes: NotesStore | None) -> list[Card]:
    """Every card once. One unreadable source must not hide the others."""
    sources: list[Callable[[], Iterable[Card]]] = [
        lambda: _from_quizzes(data_dir),
        lambda: _from_drafts(data_dir),
    ]
    if notes is not None:
        sources.insert(0, lambda: _from_notes(notes.vault))
    cards: dict[str, Card] = {}
    for source in sources:
        try:
            for card in source():
                cards.setdefault(card.id, card)
        except (PonkiError, OSError):
            continue
    return list(cards.values())


# ---------------------------------------------------------------- progress


class Progress(BaseModel):
    interval: int = 0  # days until the next review; 0 while it is not known
    ease: float = 2.3
    due: date
    lapses: int = 0


class Session(BaseModel):
    kind: Literal["repaso", "simulacro"]
    cards: list[str]
    index: int = 0
    shown: bool = False  # the answer is visible
    asking: bool = False  # mock exam: questions first, answers when it ends
    grades: dict[str, int] = {}
    started_at: AwareDatetime


class StudyState(BaseModel):
    progress: dict[str, Progress] = {}
    session: Session | None = None
    new_day: date | None = None
    new_seen: int = 0


class StudyStore:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.path = data_dir / "study" / "progress.json"

    def load(self) -> StudyState:
        try:
            return StudyState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return StudyState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable") from None

    def save(self, state: StudyState) -> None:
        write_private(self.path, state.model_dump_json(indent=1))


def schedule(old: Progress | None, grade: int, today: date, exam: date | None) -> Progress:
    """SM-2 reduced to three answers. An exam pulls the next review in, never past it."""
    before = old or Progress(due=today)
    ease, interval, lapses = before.ease, before.interval, before.lapses
    if grade == AGAIN:
        ease, interval, lapses = max(1.3, ease - 0.2), 0, lapses + 1
    elif grade == HARD:
        ease, interval = max(1.3, ease - 0.1), max(1, round(interval * 1.2))
    else:
        steps = {0: 1, 1: 3, 2: 4}
        interval = steps.get(interval) or round(interval * ease)
    wait = max(1, min(interval, 180))
    if exam is not None and exam > today:
        # At least one more look before the exam, halfway through what is left.
        wait = min(wait, max(1, (exam - today).days // 2))
    return Progress(interval=interval, ease=ease, due=today + timedelta(days=wait), lapses=lapses)


def strength(progress: Progress | None) -> float:
    return min(1.0, progress.interval / MASTERED_DAYS) if progress else 0.0


def exam_dates(
    snapshot: Snapshot | None, notices: Iterable[Notice], now: datetime
) -> list[tuple[str, date]]:
    """(course, day) of announced exams and quizzes, soonest first."""
    if snapshot is None:
        return []
    found = []
    for item in pending(snapshot, now, now + EXAM_AHEAD, notices):
        tokens, _ = _tokens_and_numbers(item.name)
        if _exam_subtype(tokens, item.kind) and item.kind != "assign":
            found.append((clean_course_name(item.course), item.when.astimezone(LOCAL).date()))
    return found


def _exam_for(course: str, exams: Sequence[tuple[str, date]], today: date) -> date | None:
    return next((day for name, day in exams if day >= today and _same_course(name, course)), None)


def due_cards(
    cards: Sequence[Card], state: StudyState, today: date, exams: Sequence[tuple[str, date]]
) -> list[Card]:
    """Reviews that are due and a few new cards; courses with the nearest exam first."""
    room = NEW_PER_DAY - (state.new_seen if state.new_day == today else 0)
    near = {c.course: _exam_for(c.course, exams, today) or date.max for c in cards}
    old = [c for c in cards if (p := state.progress.get(c.id)) and p.due <= today]
    new = [c for c in cards if c.id not in state.progress]
    old.sort(key=lambda c: (near[c.course], state.progress[c.id].due))
    new.sort(key=lambda c: near[c.course])  # stable: keeps the order of the notes
    return [*old, *new[: max(0, room)]]


def mastery(cards: Iterable[Card], state: StudyState) -> dict[tuple[str, str], tuple[float, int]]:
    """(course, topic) -> (0..1, cards). A card never seen counts as not known."""
    groups: dict[tuple[str, str], list[float]] = {}
    for card in cards:
        value = strength(state.progress.get(card.id))
        groups.setdefault((card.course, card.topic), []).append(value)
    return {k: (sum(v) / len(v), len(v)) for k, v in groups.items()}


def summary_line(
    data_dir: Path,
    notes: NotesStore | None,
    snapshot: Snapshot | None,
    notices: Sequence[Notice],
    now: datetime,
    *,
    html: bool = False,
) -> str:
    """For the daily summary, or ``""`` when there is nothing to study."""
    fmt, today = Fmt(html=html), now.astimezone(LOCAL).date()
    cards = collect(data_dir, notes)
    state, exams = StudyStore(data_dir).load(), exam_dates(snapshot, notices, now)
    lines = []
    if due := due_cards(cards, state, today, exams):
        lines.append(f"🧠 {fmt.b(f'{len(due)} para repasar hoy')} · /repaso")
    for course in dict.fromkeys(c.course for c in cards):
        exam = _exam_for(course, exams, today)
        if exam is None or exam - today > SOON:
            continue
        mine = [c for c in cards if c.course == course]
        level = sum(strength(state.progress.get(c.id)) for c in mine) / len(mine)
        days = (exam - today).days
        when = {0: "hoy", 1: "mañana"}.get(days, f"en {days} días")
        lines.append(f"🎯 Evaluación de {fmt.esc(course)} {when}: dominio {level:.0%} · /simulacro")
    return "\n".join(lines)


# ---------------------------------------------------------------- Telegram


def _button(label: str, action: str) -> dict[str, str]:
    return {"text": label, "callback_data": f"study:{action}"}


class StudyChat:
    """/repaso, /simulacro and /dominio, driven by buttons. Nothing here calls a model."""

    def __init__(
        self, data_dir: Path, notes: NotesStore | None, now: Callable[[], datetime]
    ) -> None:
        self.data_dir, self.notes, self.now = data_dir, notes, now
        self.store = StudyStore(data_dir)

    def _cards(self) -> list[Card]:
        return collect(self.data_dir, self.notes)

    def command(
        self, text: str, snapshot: Snapshot | None, notices: Sequence[Notice], *, html: bool = True
    ) -> TelegramReply:
        fmt = Fmt(html=html)
        parts = text.split()
        name, words = parts[0].split("@")[0].lower(), parts[1:]
        count = int(words.pop()) if words and words[-1].isdecimal() and len(words[-1]) < 4 else 0
        cards = self._cards()
        if not cards:
            return TelegramReply(
                "Aún no tengo preguntas tuyas. Salen de las notas «Preguntas» de Obsidian, de "
                "los cuestionarios ya calificados y de los borradores que preparas."
            )
        wanted = fold_ascii(" ".join(words))
        if wanted:
            cards = [c for c in cards if _wants(wanted, c.course)]
            if not cards:
                return TelegramReply(f"No tengo preguntas de {fmt.b(' '.join(words))}.")
        state, now = self.store.load(), self.now()
        today, exams = now.astimezone(LOCAL).date(), exam_dates(snapshot, notices, now)
        if name == "/dominio":
            return self._mastery(cards, state, today, exams, fmt)
        if name == "/simulacro":
            size = min(count or 10, MAX_EXAM, len(cards))
            chosen = _mock_exam(cards, state, size)
            state.session = Session(kind="simulacro", cards=chosen, asking=True, started_at=now)
        else:
            chosen = [c.id for c in due_cards(cards, state, today, exams)[: count or SESSION_CARDS]]
            if not chosen:
                return TelegramReply("✅ Nada que repasar hoy. Puedes probar con /simulacro.")
            state.session = Session(kind="repaso", cards=chosen, started_at=now)
        self.store.save(state)
        return self._screen(state, {c.id: c for c in cards}, fmt)

    def click(
        self, data: str, snapshot: Snapshot | None, notices: Sequence[Notice]
    ) -> TelegramReply:
        """``show:CARD``, ``next:CARD``, ``grade:CARD:N`` or ``stop``. Old buttons do nothing."""
        fmt, state = Fmt(html=True), self.store.load()
        session = state.session
        action, _, rest = data.partition(":")
        if session is None:
            return TelegramReply("Esa sesión ya terminó. Empieza otra con /repaso o /simulacro.")
        cards = {c.id: c for c in self._cards()}
        if action == "stop":
            return self._finish(state, cards, fmt)
        card, _, grade = rest.partition(":")
        if session.index >= len(session.cards) or session.cards[session.index] != card:
            return TelegramReply("Esa pregunta ya pasó. Sigue con la última que te mostré.")
        if action == "next" and session.asking:
            session.index += 1
            if session.index == len(session.cards):
                session.index, session.asking = 0, False
        elif action == "show" and not session.asking:
            session.shown = True
        elif action == "grade" and session.shown and grade in ("0", "1", "2"):
            self._grade(state, card, int(grade), cards, exam_dates(snapshot, notices, self.now()))
            session.shown, session.index = False, session.index + 1
        else:
            return TelegramReply("Usa los botones de la última pregunta.")
        if session.index >= len(session.cards):
            return self._finish(state, cards, fmt)
        self.store.save(state)
        return self._screen(state, cards, fmt)

    def _grade(
        self,
        state: StudyState,
        card: str,
        grade: int,
        cards: dict[str, Card],
        exams: Sequence[tuple[str, date]],
    ) -> None:
        session, today = state.session, self.now().astimezone(LOCAL).date()
        if session is None or card not in cards:
            return
        if state.new_day != today:
            state.new_day, state.new_seen = today, 0
        first_time = card not in session.grades
        if card not in state.progress:
            state.new_seen += 1
        if first_time:  # the second look of a session is practice, not evidence of memory
            exam = _exam_for(cards[card].course, exams, today)
            state.progress[card] = schedule(state.progress.get(card), grade, today, exam)
            session.grades[card] = grade
            if grade == AGAIN and session.kind == "repaso":
                session.cards.append(card)

    def _screen(self, state: StudyState, cards: dict[str, Card], fmt: Fmt) -> TelegramReply:
        session = state.session
        assert session is not None  # noqa: S101
        while session.index < len(session.cards) and session.cards[session.index] not in cards:
            session.cards.pop(session.index)  # its note was changed or deleted meanwhile
        if session.index >= len(session.cards):
            return self._finish(state, cards, fmt)
        self.store.save(state)
        card = cards[session.cards[session.index]]
        place = f"{session.index + 1}/{len(session.cards)}"
        title = "Simulacro" if session.kind == "simulacro" else "Repaso"
        blocks = [
            f"🧠 {fmt.b(f'{title} {place}')} {fmt.i(card.course)}\n{fmt.i(card.topic)}",
            fmt.esc(card.question[:2500]),
        ]
        if session.asking:
            if session.index == 0:
                minutes = len(session.cards) * MINUTES_PER_QUESTION
                blocks.insert(
                    1,
                    f"Contesta en papel, sin apuntes, en unos {minutes} minutos. "
                    "Al final ves las respuestas y te calificas.",
                )
            row = [_button("Siguiente", f"next:{card.id}")]
        elif not session.shown:
            row = [_button("Ver respuesta", f"show:{card.id}")]
        else:
            blocks.append(f"{fmt.b('Respuesta')}\n{fmt.esc(card.answer[:1200])}")
            blocks.append(fmt.i(f"Fuente: {card.source}"))
            row = [
                _button("❌ No la sabía", f"grade:{card.id}:{AGAIN}"),
                _button("😐 Costó", f"grade:{card.id}:{HARD}"),
                _button("✅ Bien", f"grade:{card.id}:{GOOD}"),
            ]
        return TelegramReply(
            "\n\n".join(blocks), {"inline_keyboard": [row, [_button("Terminar", "stop")]]}
        )

    def _finish(self, state: StudyState, cards: dict[str, Card], fmt: Fmt) -> TelegramReply:
        session, state.session = state.session, None
        self.store.save(state)
        if session is None or not session.grades:
            return TelegramReply("Sesión terminada sin preguntas calificadas.")
        grades = {i: g for i, g in session.grades.items() if i in cards}
        good = sum(1 for g in grades.values() if g == GOOD)
        title = "Simulacro terminado" if session.kind == "simulacro" else "Repaso terminado"
        blocks = [f"🏁 {fmt.b(title)}\nBien: {fmt.b(f'{good}/{len(grades)}')}"]
        if session.kind == "simulacro":
            minutes = max(1, round((self.now() - session.started_at).total_seconds() / 60))
            blocks[0] += f" · {minutes} min"
        if missed := dict.fromkeys(cards[i].topic for i, g in grades.items() if g != GOOD):
            blocks.append("Refuerza:\n" + "\n".join(f"• {fmt.esc(t)}" for t in list(missed)[:8]))
        blocks.append("Mira cómo vas por tema con /dominio.")
        return TelegramReply("\n\n".join(blocks))

    @staticmethod
    def _mastery(
        cards: list[Card],
        state: StudyState,
        today: date,
        exams: Sequence[tuple[str, date]],
        fmt: Fmt,
    ) -> TelegramReply:
        topics = mastery(cards, state)
        blocks = [f"🎯 {fmt.b('Dominio por tema')}"]
        for course in dict.fromkeys(c.course for c in cards):
            mine = sorted((v, t) for (name, t), v in topics.items() if name == course)
            total = sum(n for (_, n), _ in mine)
            level = sum(v * n for (v, n), _ in mine) / total
            exam = _exam_for(course, exams, today)
            head = f"{fmt.b(course)} · {level:.0%}"
            if exam:
                head += f" · evaluación el {exam:%d/%m}"
            lines = [
                f"{'🔴' if v < WEAK else '🟢'} {v:.0%} {fmt.esc(topic[:80])} ({n})"
                for (v, n), topic in mine[:6]
            ]
            if len(mine) > 6:
                lines.append(f"… y {len(mine) - 6} temas más")
            blocks.append("\n".join([head, *lines]))
        blocks.append(
            fmt.i(
                f"100 % = recuerdas todas las preguntas del tema tras {MASTERED_DAYS} días. "
                "Mide tu memoria con estas preguntas, no la nota que sacarás."
            )
        )
        shown, size = [], 0
        for block in blocks:  # Telegram allows 4096 characters
            if size + len(block) < 3800:
                shown.append(block)
                size += len(block)
        return TelegramReply("\n\n".join(shown))


def _wants(wanted: str, course: str) -> bool:
    folded = fold_ascii(course)
    return wanted in folded or _same_course(wanted, course)


def _mock_exam(cards: Sequence[Card], state: StudyState, size: int) -> list[str]:
    """Every topic gets a turn; inside each one, what is known least goes first."""
    picker = random.Random()  # noqa: S311 - order of study questions
    topics: dict[tuple[str, str], list[Card]] = {}
    for card in picker.sample(list(cards), len(cards)):
        topics.setdefault((card.course, card.topic), []).append(card)
    for group in topics.values():
        group.sort(key=lambda c: strength(state.progress.get(c.id)), reverse=True)
    chosen: list[str] = []
    while len(chosen) < size:
        for group in topics.values():
            if group and len(chosen) < size:
                chosen.append(group.pop().id)
    return picker.sample(chosen, len(chosen))
