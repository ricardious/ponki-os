"""Nightly self-assessment practice worksheets from locally captured quizzes.

Turns quizzes stored in ``quizzes.db`` into answer-hidden practice exams so the owner can
genuinely answer every question themselves in the evening, see their personal score and
mistakes, save a study summary to Obsidian, and clear nightly Telegram reminders.

Everything stays strictly local on the owner's PC: no questions, images, or answers are
ever uploaded to Neon or Vercel.
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from ponki_contracts.quizzes import (
    ContentBlock,
    QuestionType,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)
from ponki_worker.academic.alerts import LOCAL
from ponki_worker.academic.session import write_private
from ponki_worker.errors import ConfigurationError, PonkiError
from ponki_worker.multimodal.cache import MediaCache
from ponki_worker.notes.vault import NotesStore, line, render_note, safe_name
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.telegram import Fmt, TelegramSender

PRACTICE_REMINDER_HOUR = 20
_FINISHED_STATUSES = frozenset({"completed", "partially_completed"})
_NUM_CLEAN_RE = re.compile(r"[^0-9eE.+\-,]")


# ---------------------------------------------------------------- models & store


class PracticeAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    selected: list[int] = Field(default_factory=list)
    answer_text: str | None = None
    answer_fields: dict[str, str] = Field(default_factory=dict)

    def is_empty(self) -> bool:
        if self.selected:
            return False
        if self.answer_text is not None and self.answer_text.strip():
            return False
        return not any(v.strip() for v in self.answer_fields.values())


class PracticeQuestionFeedback(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    question_id: str
    question_index: int
    question_type: str
    user_answer: PracticeAnswer
    reference_selected: list[int] = Field(default_factory=list)
    reference_text: str | None = None
    reference_fields: dict[str, str] = Field(default_factory=dict)
    reference_source: Literal["official_correct", "official_wrong_ai", "ai_pending", "none"]
    grading_note: str | None = None
    verdict: Literal["correct", "incorrect", "self_review", "unanswered", "no_reference"]
    user_display: str
    reference_display: str


class PracticeAttempt(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    attempt_id: str
    submitted_at: AwareDatetime
    source: Literal["web", "telegram", "cli"]
    total_questions: int
    answered_count: int
    correct_count: int
    incorrect_count: int
    self_review_count: int
    unanswered_count: int
    gradable_count: int
    accuracy: float | None = None
    obsidian_note_path: str | None = None
    items: list[PracticeQuestionFeedback] = Field(default_factory=list)


class PracticeRunRecord(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    run_id: str
    draft_answers: dict[str, PracticeAnswer] = Field(default_factory=dict)
    draft_updated_at: AwareDatetime | None = None
    attempts: list[PracticeAttempt] = Field(default_factory=list)


class TelegramPracticeSession(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    run_id: str
    current_index: int = 0
    started_at: AwareDatetime


class PracticeState(BaseModel):
    # A field added by a newer version must not make this one fail after a rollback.
    model_config = ConfigDict(extra="ignore")

    runs: dict[str, PracticeRunRecord] = Field(default_factory=dict)
    telegram_session: TelegramPracticeSession | None = None
    nightly_reminder_hour: int = Field(default=PRACTICE_REMINDER_HOUR, ge=0, le=23)


class QuizPracticeStore:
    """Private JSON persistence for practice drafts, completed attempts and Telegram session."""

    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "quizzes" / "practice.json"

    def load(self) -> PracticeState:
        try:
            return PracticeState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return PracticeState()
        except (OSError, ValidationError):
            raise ConfigurationError(f"{self.path} is unreadable") from None

    def save(self, state: PracticeState) -> None:
        write_private(self.path, state.model_dump_json(indent=2))


# ---------------------------------------------------------------- helpers


def _norm_text(value: str | None) -> str:
    return " ".join((value or "").strip().casefold().split())


def _parse_number(value: str | None) -> float | None:
    if not value:
        return None
    cleaned = value.strip().replace(" ", "")
    if "," in cleaned and "." not in cleaned:
        cleaned = cleaned.replace(",", ".")
    cleaned = _NUM_CLEAN_RE.sub("", cleaned)
    try:
        return float(cleaned)
    except ValueError:
        return None


def _blocks_plain_text(blocks: list[ContentBlock]) -> str:
    parts: list[str] = []
    for blk in blocks:
        if blk.type in ("text", "latex", "table") and blk.value.strip():
            parts.append(blk.value.strip())
        elif blk.type == "image":
            parts.append("[Imagen]")
    return "\n".join(parts).strip()


def _option_label(question: QuizQuestionRecord, option_id: int) -> str:
    for idx, opt in enumerate(question.options, 1):
        if opt.id == option_id:
            txt = _blocks_plain_text(opt.content)
            return f"{idx}. {txt}" if txt else f"Opción {idx}"
    return f"Opción {option_id}"


def _format_answer_display(question: QuizQuestionRecord, answer: PracticeAnswer) -> str:
    if answer.is_empty():
        return "(sin responder)"
    if answer.selected:
        return "; ".join(_option_label(question, opt_id) for opt_id in sorted(set(answer.selected)))
    if answer.answer_fields:
        return "; ".join(f"{k}: {v}" for k, v in answer.answer_fields.items() if v.strip())
    return (answer.answer_text or "").strip() or "(sin responder)"


def _format_reference_display(
    question: QuizQuestionRecord, result: QuizQuestionResultIn | None
) -> str:
    if result is None:
        return "(sin referencia)"
    if result.selected:
        return "; ".join(_option_label(question, opt_id) for opt_id in sorted(set(result.selected)))
    if result.answer_fields:
        return "; ".join(f"{k}: {v}" for k, v in result.answer_fields.items() if v.strip())
    if result.answer_text and result.answer_text.strip():
        return result.answer_text.strip()
    return "(sin referencia)"


def _resolve_block_image(
    evidence_dir: Path | None, run_id: str, block: ContentBlock
) -> tuple[str | None, bytes | None, str | None]:
    """Return ``(data_uri, raw_bytes, mime_type)`` for an image block when cached locally."""
    if block.type != "image":
        return None, None, None
    if block.asset_id and evidence_dir is not None:
        media_root = evidence_dir / "media"
        if media_root.is_dir():
            cache = MediaCache(media_root, attempt_scope=run_id)
            loaded = cache.read_bytes(block.asset_id)
            if loaded is not None:
                raw, asset = loaded
                b64 = base64.b64encode(raw).decode("ascii")
                return f"data:{asset.mime_type};base64,{b64}", raw, asset.mime_type
    if block.value.startswith("data:image/"):
        return block.value, None, block.mime_type or "image/png"
    return None, None, None


def _serialize_blocks(
    evidence_dir: Path | None, run_id: str, blocks: list[ContentBlock]
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for blk in blocks:
        item: dict[str, Any] = {
            "type": blk.type,
            "value": "" if blk.type == "image" else blk.value,
            "mime_type": blk.mime_type,
            "asset_id": blk.asset_id,
            "width": blk.width,
            "height": blk.height,
        }
        if blk.type == "image":
            uri, _, mime = _resolve_block_image(evidence_dir, run_id, blk)
            item["image_data_uri"] = uri
            if mime:
                item["mime_type"] = mime
        out.append(item)
    return out


def _grade_question(
    question: QuizQuestionRecord,
    user_answer: PracticeAnswer,
    result: QuizQuestionResultIn | None,
) -> PracticeQuestionFeedback:
    ref_selected = list(result.selected) if result else []
    ref_text = result.answer_text if result else None
    ref_fields = dict(result.answer_fields) if result else {}
    grading_note = result.grading_note if result else None

    has_ref = bool(ref_selected or (ref_text and ref_text.strip()) or ref_fields)
    if not has_ref or result is None:
        ref_source: Literal["official_correct", "official_wrong_ai", "ai_pending", "none"] = "none"
    elif result.correct is True:
        ref_source = "official_correct"
    elif result.correct is False:
        ref_source = "official_wrong_ai"
    else:
        ref_source = "ai_pending"

    user_disp = _format_answer_display(question, user_answer)
    ref_disp = _format_reference_display(question, result)

    if user_answer.is_empty():
        verdict: Literal["correct", "incorrect", "self_review", "unanswered", "no_reference"] = (
            "unanswered"
        )
    elif ref_source == "none":
        verdict = "no_reference"
    elif ref_source == "official_wrong_ai":
        # Never mark a match with a known-wrong AI answer as "correct".
        verdict = "self_review"
    elif question.question_type in (
        QuestionType.SINGLE_CHOICE,
        QuestionType.MULTIPLE_CHOICE,
        QuestionType.TRUE_FALSE,
        QuestionType.SELECT,
    ):
        verdict = "correct" if set(user_answer.selected) == set(ref_selected) else "incorrect"
    elif question.question_type is QuestionType.NUMERIC:
        u_num = _parse_number(user_answer.answer_text)
        r_num = _parse_number(ref_text)
        if u_num is not None and r_num is not None:
            verdict = "correct" if abs(u_num - r_num) <= 1e-4 else "incorrect"
        else:
            same = _norm_text(user_answer.answer_text) == _norm_text(ref_text)
            verdict = "correct" if same else "incorrect"
    elif question.question_type is QuestionType.MATCHING:
        if not ref_fields:
            verdict = "no_reference"
        else:
            all_match = all(
                _norm_text(user_answer.answer_fields.get(k)) == _norm_text(v)
                for k, v in ref_fields.items()
            )
            verdict = "correct" if all_match else "incorrect"
    elif question.question_type is QuestionType.TEXT:
        if _norm_text(user_answer.answer_text) == _norm_text(ref_text):
            verdict = "correct"
        else:
            verdict = "self_review"
    else:
        verdict = "self_review"

    return PracticeQuestionFeedback(
        question_id=question.question_id,
        question_index=question.question_index,
        question_type=question.question_type.value,
        user_answer=user_answer,
        reference_selected=ref_selected,
        reference_text=ref_text,
        reference_fields=ref_fields,
        reference_source=ref_source,
        grading_note=grading_note,
        verdict=verdict,
        user_display=user_disp,
        reference_display=ref_disp,
    )


def _save_practice_note_to_obsidian(
    notes_store: NotesStore | None,
    *,
    run: dict[str, Any],
    questions: list[QuizQuestionRecord],
    attempt: PracticeAttempt,
) -> Path | None:
    """Write a post-practice review note to Obsidian without touching manual notes."""
    if notes_store is None:
        return None
    try:
        vault = notes_store.vault
    except ConfigurationError:
        return None
    if not vault.is_dir():
        return None

    target_dir = vault / "Universidad" / "Prácticas"
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = attempt.submitted_at.astimezone(LOCAL).strftime("%Y-%m-%d_%H%M")
    title = f"Práctica Quiz {run['quiz_id']} ({run['target_slug']})"
    base = safe_name(f"{title} - {stamp}")
    dest = target_dir / f"{base}.md"
    if dest.exists():
        dest = target_dir / f"{base}-{attempt.attempt_id[:6]}.md"

    q_by_id = {q.question_id: q for q in questions}
    pct = f"{attempt.accuracy * 100:.0f}%" if attempt.accuracy is not None else "pendiente"
    body: list[str] = [
        f"Fecha: {attempt.submitted_at.astimezone(LOCAL).strftime('%Y-%m-%d %H:%M')} · "
        f"Canal: {attempt.source}",
        f"Resultado: **{attempt.correct_count}/{attempt.gradable_count}** ({pct}) · "
        f"Por revisar: {attempt.self_review_count} · Sin responder: {attempt.unanswered_count}",
        "",
        "## Preguntas a reforzar",
        "",
    ]
    weak = [item for item in attempt.items if item.verdict != "correct"]
    if not weak:
        body.append("¡Excelente! Contestaste correctamente todas las preguntas calificables.")
    else:
        for item in weak:
            q = q_by_id.get(item.question_id)
            prompt = _blocks_plain_text(q.content) if q else item.question_id
            body.append(f"### Pregunta {item.question_index + 1} ({item.verdict})")
            body.append(prompt or "(sin texto)")
            body.append(f"- **Tu respuesta:** {line(item.user_display)}")
            body.append(
                f"- **Referencia ({item.reference_source}):** {line(item.reference_display)}"
            )
            if item.grading_note:
                body.append(f"- **Nota:** {line(item.grading_note)}")
            body.append("")

    md = render_note(
        {
            "tipo": "practica_cuestionario",
            "quiz_id": str(run["quiz_id"]),
            "target": line(str(run["target_slug"])),
            "run_id": line(str(run["run_id"])),
            "origen": "ponki-practice",
        },
        title,
        body,
    )
    dest.write_text(md, encoding="utf-8")
    return dest


# ---------------------------------------------------------------- service


class QuizPracticeService:
    """Reads quizzes from LocalQuizStore and manages answer-hidden personal practice runs."""

    def __init__(
        self,
        data_dir: Path,
        *,
        notes_store: NotesStore | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.data_dir = data_dir
        self.notes_store = notes_store
        self.now = now
        self.practice_store = QuizPracticeStore(data_dir)
        self._db_path = data_dir / "quizzes" / "quizzes.db"

    def _quiz_store(self) -> LocalQuizStore | None:
        if not self._db_path.is_file():
            return None
        return LocalQuizStore(self.data_dir)

    def _eligible_runs(self) -> list[tuple[dict[str, Any], list[QuizQuestionRecord]]]:
        store = self._quiz_store()
        if store is None:
            return []
        eligible: list[tuple[dict[str, Any], list[QuizQuestionRecord]]] = []
        for run in store.list_runs(limit=100):
            if run["execution_status"] not in _FINISHED_STATUSES:
                continue
            questions = store.load_questions(str(run["run_id"]))
            if questions:
                eligible.append((run, questions))
        return eligible

    def list_worksheets(self) -> dict[str, Any]:
        state = self.practice_store.load()
        items: list[dict[str, Any]] = []
        pending_count = 0
        in_progress_count = 0
        completed_count = 0

        for run, questions in self._eligible_runs():
            run_id = str(run["run_id"])
            rec = state.runs.get(run_id)
            attempts = rec.attempts if rec else []
            draft_count = (
                sum(1 for a in rec.draft_answers.values() if not a.is_empty()) if rec else 0
            )
            if attempts:
                status: Literal["pending", "in_progress", "completed"] = "completed"
                completed_count += 1
            elif draft_count > 0:
                status = "in_progress"
                in_progress_count += 1
                pending_count += 1
            else:
                status = "pending"
                pending_count += 1

            best_attempt = max(
                attempts,
                key=lambda a: (a.accuracy if a.accuracy is not None else -1.0, a.correct_count),
                default=None,
            )
            latest = attempts[-1] if attempts else None
            items.append(
                {
                    "run_id": run_id,
                    "quiz_id": str(run["quiz_id"]),
                    "target_slug": str(run["target_slug"]),
                    "provider": str(run["provider"]),
                    "model": str(run["model"]),
                    "evaluation_status": str(run["evaluation_status"]),
                    "created_at": str(run["created_at"]),
                    "question_count": len(questions),
                    "has_images": any(q.has_images for q in questions),
                    "status": status,
                    "draft_answered_count": draft_count,
                    "attempts_count": len(attempts),
                    "best_correct": best_attempt.correct_count if best_attempt else None,
                    "best_gradable": best_attempt.gradable_count if best_attempt else None,
                    "best_accuracy": best_attempt.accuracy if best_attempt else None,
                    "last_completed_at": latest.submitted_at.isoformat() if latest else None,
                }
            )

        # Pending & in_progress first, then completed (each newest first by created_at)
        items.sort(key=lambda item: (item["status"] == "completed", item["created_at"]))
        # Keep pending newest-first while staying before completed
        pending_items = sorted(
            [i for i in items if i["status"] != "completed"],
            key=lambda i: i["created_at"],
            reverse=True,
        )
        done_items = sorted(
            [i for i in items if i["status"] == "completed"],
            key=lambda i: i["created_at"],
            reverse=True,
        )
        return {
            "pending_count": pending_count,
            "in_progress_count": in_progress_count,
            "completed_count": completed_count,
            "nightly_reminder_hour": state.nightly_reminder_hour,
            "items": [*pending_items, *done_items],
        }

    def pending_worksheets(self) -> list[dict[str, Any]]:
        return [item for item in self.list_worksheets()["items"] if item["status"] != "completed"]

    def get_worksheet(self, run_id: str) -> dict[str, Any] | None:
        store = self._quiz_store()
        if store is None:
            return None
        run = store.load_run(run_id)
        if run is None or run["execution_status"] not in _FINISHED_STATUSES:
            return None
        questions = store.load_questions(run_id)
        if not questions:
            return None

        state = self.practice_store.load()
        rec = state.runs.get(run_id)
        ev_dir = Path(str(run["evidence_dir"])) if run.get("evidence_dir") else None

        # Answer-hidden question list: NEVER include reference answers or AI selections here.
        serialized_questions: list[dict[str, Any]] = []
        for q in questions:
            serialized_questions.append(
                {
                    "question_id": q.question_id,
                    "question_index": q.question_index,
                    "question_type": q.question_type.value,
                    "has_images": q.has_images,
                    "content": _serialize_blocks(ev_dir, run_id, q.content),
                    "options": [
                        {
                            "id": opt.id,
                            "option_key": opt.option_key,
                            "content": _serialize_blocks(ev_dir, run_id, opt.content),
                        }
                        for opt in q.options
                    ],
                    "matching_prompts": list(q.metadata.get("matching_prompts") or []),
                    "matching_choices": list(q.metadata.get("matching_choices") or []),
                }
            )

        attempts = [a.model_dump(mode="json") for a in reversed(rec.attempts)] if rec else []
        draft_answers = (
            {k: v.model_dump(mode="json") for k, v in rec.draft_answers.items()} if rec else {}
        )
        has_draft = bool(rec and any(not v.is_empty() for v in rec.draft_answers.values()))
        status = "completed" if attempts else ("in_progress" if has_draft else "pending")
        return {
            "run_id": run_id,
            "quiz_id": str(run["quiz_id"]),
            "target_slug": str(run["target_slug"]),
            "evaluation_status": str(run["evaluation_status"]),
            "created_at": str(run["created_at"]),
            "status": status,
            "question_count": len(questions),
            "questions": serialized_questions,
            "draft_answers": draft_answers,
            "draft_updated_at": (
                rec.draft_updated_at.isoformat() if rec and rec.draft_updated_at else None
            ),
            "attempts": attempts,
        }

    def save_draft(self, run_id: str, answers: dict[str, PracticeAnswer]) -> dict[str, Any]:
        store = self._quiz_store()
        if store is None or store.load_run(run_id) is None:
            raise ConfigurationError(f"unknown practice run: {run_id}")
        valid_ids = {q.question_id for q in store.load_questions(run_id)}
        cleaned = {k: v for k, v in answers.items() if k in valid_ids and not v.is_empty()}
        now = self.now()
        state = self.practice_store.load()
        rec = state.runs.get(run_id) or PracticeRunRecord(run_id=run_id)
        rec = rec.model_copy(update={"draft_answers": cleaned, "draft_updated_at": now})
        state.runs[run_id] = rec
        self.practice_store.save(state)
        return {
            "run_id": run_id,
            "draft_answered_count": len(cleaned),
            "draft_updated_at": now.isoformat(),
        }

    def reset_draft(self, run_id: str) -> dict[str, Any]:
        store = self._quiz_store()
        if store is None or store.load_run(run_id) is None:
            raise ConfigurationError(f"unknown practice run: {run_id}")
        state = self.practice_store.load()
        rec = state.runs.get(run_id) or PracticeRunRecord(run_id=run_id)
        rec = rec.model_copy(update={"draft_answers": {}, "draft_updated_at": None})
        state.runs[run_id] = rec
        self.practice_store.save(state)
        return {"run_id": run_id, "reset": True}

    def submit_attempt(
        self,
        run_id: str,
        answers: dict[str, PracticeAnswer],
        *,
        source: Literal["web", "telegram", "cli"] = "web",
    ) -> PracticeAttempt:
        store = self._quiz_store()
        if store is None:
            raise ConfigurationError(f"unknown practice run: {run_id}")
        run = store.load_run(run_id)
        if run is None:
            raise ConfigurationError(f"unknown practice run: {run_id}")
        questions = store.load_questions(run_id)
        if not questions:
            raise ConfigurationError(f"run {run_id} has no saved questions")
        results_by_id = {r.question_id: r for r in store.load_results(run_id)}

        feedback: list[PracticeQuestionFeedback] = []
        for q in questions:
            ans = answers.get(q.question_id) or PracticeAnswer()
            feedback.append(_grade_question(q, ans, results_by_id.get(q.question_id)))

        correct_count = sum(1 for f in feedback if f.verdict == "correct")
        incorrect_count = sum(1 for f in feedback if f.verdict == "incorrect")
        self_review_count = sum(1 for f in feedback if f.verdict == "self_review")
        unanswered_count = sum(1 for f in feedback if f.verdict == "unanswered")
        answered_count = len(questions) - unanswered_count
        gradable_count = correct_count + incorrect_count
        accuracy = (correct_count / gradable_count) if gradable_count > 0 else None

        now = self.now()
        attempt = PracticeAttempt(
            attempt_id=uuid4().hex[:12],
            submitted_at=now,
            source=source,
            total_questions=len(questions),
            answered_count=answered_count,
            correct_count=correct_count,
            incorrect_count=incorrect_count,
            self_review_count=self_review_count,
            unanswered_count=unanswered_count,
            gradable_count=gradable_count,
            accuracy=accuracy,
            items=feedback,
        )
        note_path = _save_practice_note_to_obsidian(
            self.notes_store, run=run, questions=questions, attempt=attempt
        )
        if note_path is not None:
            attempt = attempt.model_copy(update={"obsidian_note_path": str(note_path)})

        state = self.practice_store.load()
        rec = state.runs.get(run_id) or PracticeRunRecord(run_id=run_id)
        rec = rec.model_copy(
            update={
                "draft_answers": {},
                "draft_updated_at": None,
                "attempts": [*rec.attempts, attempt],
            }
        )
        state.runs[run_id] = rec
        if state.telegram_session and state.telegram_session.run_id == run_id:
            state.telegram_session = None
        self.practice_store.save(state)
        return attempt

    def export_offline_html(self, run_id: str) -> str:
        """Build a self-contained offline HTML practice exam with hidden answers until submit."""
        worksheet = self.get_worksheet(run_id)
        store = self._quiz_store()
        if worksheet is None or store is None:
            raise ConfigurationError(f"unknown practice run: {run_id}")
        questions = store.load_questions(run_id)
        results_by_id = {r.question_id: r for r in store.load_results(run_id)}

        answer_key = {}
        for q in questions:
            res = results_by_id.get(q.question_id)
            answer_key[q.question_id] = {
                "selected": list(res.selected) if res else [],
                "text": res.answer_text if res else "",
                "display": _format_reference_display(q, res),
                "correct_in_moodle": res.correct if res else None,
                "note": res.grading_note if res else "",
            }

        title = html_lib.escape(
            f"Práctica PonkiOS — Quiz {worksheet['quiz_id']} ({worksheet['target_slug']})"
        )
        q_json = json.dumps(worksheet["questions"], ensure_ascii=False).replace("</", "<\\/")
        k_json = json.dumps(answer_key, ensure_ascii=False).replace("</", "<\\/")
        return (
            _OFFLINE_HTML_TEMPLATE.replace("__TITLE__", title)
            .replace("__QUESTIONS__", q_json)
            .replace("__KEY__", k_json)
        )


_OFFLINE_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
  body {
    background:#0d1117; color:#e6edf3; max-width:860px; margin:0 auto;
    padding:24px; line-height:1.5;
    font-family:ui-monospace,SFMono-Regular,Menlo,monospace;
  }
  .card { background:#161b22; border:1px solid #30363d; border-radius:8px;
          padding:16px; margin:16px 0; }
  .opt { display:block; padding:8px 10px; margin:6px 0;
         border:1px solid #30363d; border-radius:6px; cursor:pointer; }
  .opt:hover { background:#1f2630; }
  img { max-width:100%; max-height:360px; border:1px solid #30363d;
        border-radius:6px; margin:8px 0; display:block; }
  textarea, input[type=text] {
    width:100%; box-sizing:border-box; background:#0d1117; color:#e6edf3;
    border:1px solid #30363d; border-radius:6px; padding:10px; font:inherit;
  }
  button {
    background:#2f81f7; color:#0d1117; border:none; border-radius:6px;
    padding:10px 16px; font:inherit; font-weight:700; cursor:pointer;
  }
  .ok { border-color:#2ea043!important; background:#0f2417!important; }
  .bad { border-color:#f85149!important; background:#2a1215!important; }
  .rev { border-color:#d29922!important; background:#272010!important; }
  .fb { margin-top:10px; padding:10px; border-radius:6px; background:#0d1117;
        border:1px solid #30363d; font-size:13px; }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p>Contesta las preguntas sin ver las respuestas. Al pulsar
<strong>Calificar y revisar</strong> se revelan las referencias.</p>
<div id="root"></div>
<div style="margin-top:20px;display:flex;gap:12px;align-items:center">
  <button id="gradeBtn" type="button">Calificar y revisar</button>
  <span id="summary"></span>
</div>
<script>
const QUESTIONS = __QUESTIONS__;
const KEY = __KEY__;
const root = document.getElementById('root');
function renderBlocks(blocks) {
  const wrap = document.createElement('div');
  for (const b of blocks) {
    if (b.type === 'image' && b.image_data_uri) {
      const img = document.createElement('img');
      img.src = b.image_data_uri;
      wrap.appendChild(img);
    } else if (b.value) {
      const p = document.createElement('p');
      p.textContent = b.value;
      wrap.appendChild(p);
    }
  }
  return wrap;
}
const CHOICE = ['single_choice','multiple_choice','true_false','select'];
for (const q of QUESTIONS) {
  const card = document.createElement('section');
  card.className = 'card';
  card.dataset.qid = q.question_id;
  const h = document.createElement('h3');
  h.textContent = 'Pregunta ' + (q.question_index + 1) + ' (' + q.question_type + ')';
  card.appendChild(h);
  card.appendChild(renderBlocks(q.content));
  if (CHOICE.includes(q.question_type)) {
    const multi = q.question_type === 'multiple_choice';
    for (const opt of q.options) {
      const lbl = document.createElement('label');
      lbl.className = 'opt';
      const inp = document.createElement('input');
      inp.type = multi ? 'checkbox' : 'radio';
      inp.name = 'q_' + q.question_id;
      inp.value = String(opt.id);
      lbl.appendChild(inp);
      const txt = opt.content.filter(b => b.value).map(b => b.value).join(' ');
      lbl.appendChild(document.createTextNode(' ' + txt));
      card.appendChild(lbl);
    }
  } else {
    const ta = document.createElement('textarea');
    ta.rows = 3;
    ta.name = 'q_' + q.question_id;
    ta.placeholder = 'Escribe tu respuesta aquí...';
    card.appendChild(ta);
  }
  const fb = document.createElement('div');
  fb.className = 'fb';
  fb.hidden = true;
  card.appendChild(fb);
  root.appendChild(card);
}
document.getElementById('gradeBtn').addEventListener('click', () => {
  let ok = 0, gradable = 0;
  for (const q of QUESTIONS) {
    const card = root.querySelector('[data-qid="' + q.question_id + '"]');
    const fb = card.querySelector('.fb');
    const ref = KEY[q.question_id] || {};
    let verdict = 'rev';
    if (CHOICE.includes(q.question_type)) {
      const chosen = [...card.querySelectorAll('input:checked')]
        .map(el => Number(el.value)).sort();
      const target = [...(ref.selected || [])].sort();
      if (ref.correct_in_moodle !== false && target.length > 0) {
        gradable++;
        if (JSON.stringify(chosen) === JSON.stringify(target)) { ok++; verdict = 'ok'; }
        else { verdict = 'bad'; }
      }
    }
    card.classList.remove('ok','bad','rev');
    card.classList.add(verdict);
    fb.hidden = false;
    const warn = ref.correct_in_moodle === false ? ' (IA falló en Moodle)' : '';
    const note = ref.note ? ' — ' + ref.note : '';
    fb.textContent = 'Referencia: ' + (ref.display || '(sin referencia)') + warn + note;
  }
  const msg = gradable ? 'Puntaje calificable: ' + ok + '/' + gradable : 'Revisa arriba.';
  document.getElementById('summary').textContent = msg;
});
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- nightly reminder formatting


def format_practice_reminder(pending_items: list[dict[str, Any]], *, html: bool = True) -> str:
    """Concise nightly Telegram nudge when practice worksheets are still incomplete."""
    fmt = Fmt(html=html)
    count = len(pending_items)
    noun = "práctica pendiente" if count == 1 else "prácticas pendientes"
    blocks = [f"🌙 {fmt.b(f'Tienes {count} {noun} para hoy')}"]
    lines: list[str] = []
    for idx, item in enumerate(pending_items[:8], 1):
        progress = ""
        if item.get("draft_answered_count"):
            progress = f" ({item['draft_answered_count']}/{item['question_count']} respondidas)"
        quiz_label = f"Quiz {item['quiz_id']}"
        target_label = f"({item['target_slug']})"
        lines.append(
            f"{idx}. {fmt.b(quiz_label)} {fmt.i(target_label)} · "
            f"{item['question_count']} preguntas{progress}"
        )
    blocks.append("\n".join(lines))
    blocks.append(
        f"Contéstala en la web ({fmt.code('p:practica')}) o aquí mismo con "
        f"{fmt.code('/practicar 1')}."
    )
    return "\n\n".join(blocks)


# ---------------------------------------------------------------- Telegram /practicar controller


class QuizPracticeTelegramController:
    """Non-blocking Telegram practice flow: /practicar, /responder, /saltar, /finalizar, /salir."""

    COMMANDS = frozenset({"/practicar", "/responder", "/saltar", "/finalizar", "/salir"})

    def __init__(self, service: QuizPracticeService) -> None:
        self.service = service

    async def handle_command(
        self,
        text: str,
        *,
        sender: TelegramSender | None = None,
        html: bool = True,
    ) -> str:
        parts = text.strip().split(maxsplit=1)
        cmd = parts[0].split("@")[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "/practicar":
            return await self._start_or_list(arg, sender=sender, html=html)
        if cmd == "/responder":
            return await self._answer_current(arg, sender=sender, html=html)
        if cmd == "/saltar":
            return await self._skip_current(sender=sender, html=html)
        if cmd == "/finalizar":
            return self._finish_current(html=html)
        if cmd == "/salir":
            return self._pause_current(html=html)
        return f"Comando de práctica no reconocido: {Fmt(html=html).code(cmd)}."

    async def _start_or_list(self, arg: str, *, sender: TelegramSender | None, html: bool) -> str:
        fmt = Fmt(html=html)
        listing = self.service.list_worksheets()
        items = listing["items"]
        if not items:
            return "✅ No tienes cuestionarios guardados para practicar todavía."

        if not arg:
            state = self.service.practice_store.load()
            pending_note = f"({listing['pending_count']} pendientes)"
            blocks = [f"📝 {fmt.b('Prácticas de cuestionarios')} {fmt.i(pending_note)}"]
            lines: list[str] = []
            for idx, item in enumerate(items[:10], 1):
                badge = "✅" if item["status"] == "completed" else "⏳"
                score = ""
                if item["best_correct"] is not None and item["best_gradable"]:
                    score = f" · mejor: {item['best_correct']}/{item['best_gradable']}"
                quiz_label = f"Quiz {item['quiz_id']}"
                lines.append(
                    f"{idx}. {badge} {fmt.b(quiz_label)} "
                    f"({item['question_count']} preg.{score}) — {fmt.code(f'/practicar {idx}')}"
                )
            blocks.append("\n".join(lines))
            if state.telegram_session is not None:
                blocks.append(
                    f"Sesión activa en curso. Usa {fmt.code('/responder <tu respuesta>')}, "
                    f"{fmt.code('/saltar')}, {fmt.code('/finalizar')} o {fmt.code('/salir')}."
                )
            else:
                blocks.append(
                    f"Elige una con {fmt.code('/practicar 1')} o ábrela en la web "
                    f"({fmt.code('p:practica')})."
                )
            return "\n\n".join(blocks)

        chosen = self._resolve_item(items, arg)
        if chosen is None:
            return f"No encontré esa práctica ({fmt.code(arg)}). Usa {fmt.code('/practicar')}."

        run_id = str(chosen["run_id"])
        state = self.service.practice_store.load()
        rec = state.runs.get(run_id) or PracticeRunRecord(run_id=run_id)
        store = self.service._quiz_store()
        assert store is not None  # noqa: S101
        questions = store.load_questions(run_id)

        # Resume at the first unanswered question if a draft exists.
        start_idx = 0
        for idx, q in enumerate(questions):
            ans = rec.draft_answers.get(q.question_id)
            if ans is None or ans.is_empty():
                start_idx = idx
                break

        state.runs[run_id] = rec
        state.telegram_session = TelegramPracticeSession(
            run_id=run_id, current_index=start_idx, started_at=self.service.now()
        )
        self.service.practice_store.save(state)
        return await self._render_question(run_id, start_idx, sender=sender, html=html)

    async def _answer_current(
        self, raw_answer: str, *, sender: TelegramSender | None, html: bool
    ) -> str:
        fmt = Fmt(html=html)
        state = self.service.practice_store.load()
        sess = state.telegram_session
        if sess is None:
            return f"No tienes una práctica abierta. Usa {fmt.code('/practicar')} para elegir una."
        if not raw_answer:
            return f"Escribe tu respuesta: {fmt.code('/responder <opción o texto>')}."

        store = self.service._quiz_store()
        if store is None:
            return "No encontré la base local de cuestionarios."
        questions = store.load_questions(sess.run_id)
        if not questions or sess.current_index >= len(questions):
            return self._finish_current(html=html)

        q = questions[sess.current_index]
        parsed = self._parse_telegram_answer(q, raw_answer)
        if parsed is None:
            return (
                f"No entendí esa opción para la pregunta {q.question_index + 1}. "
                f"Envía el número de opción (ej. {fmt.code('/responder 1')}) o "
                f"{fmt.code('/saltar')}."
            )

        rec = state.runs.get(sess.run_id) or PracticeRunRecord(run_id=sess.run_id)
        drafts = dict(rec.draft_answers)
        drafts[q.question_id] = parsed
        state.runs[sess.run_id] = rec.model_copy(
            update={"draft_answers": drafts, "draft_updated_at": self.service.now()}
        )

        next_idx = sess.current_index + 1
        if next_idx >= len(questions):
            self.service.practice_store.save(state)
            return self._finish_current(html=html)

        state.telegram_session = sess.model_copy(update={"current_index": next_idx})
        self.service.practice_store.save(state)
        nxt = await self._render_question(sess.run_id, next_idx, sender=sender, html=html)
        return f"✓ Respuesta guardada para P{q.question_index + 1}.\n\n{nxt}"

    async def _skip_current(self, *, sender: TelegramSender | None, html: bool) -> str:
        fmt = Fmt(html=html)
        state = self.service.practice_store.load()
        sess = state.telegram_session
        if sess is None:
            return f"No tienes una práctica abierta. Usa {fmt.code('/practicar')}."
        store = self.service._quiz_store()
        if store is None:
            return "No encontré la base local de cuestionarios."
        questions = store.load_questions(sess.run_id)
        next_idx = sess.current_index + 1
        if next_idx >= len(questions):
            return (
                "Llegaste al final de la práctica. Usa "
                f"{fmt.code('/finalizar')} para calificarla o {fmt.code('/salir')} para pausar."
            )
        state.telegram_session = sess.model_copy(update={"current_index": next_idx})
        self.service.practice_store.save(state)
        nxt = await self._render_question(sess.run_id, next_idx, sender=sender, html=html)
        return f"⏭️ Saltada P{sess.current_index + 1}.\n\n{nxt}"

    def _finish_current(self, *, html: bool) -> str:
        fmt = Fmt(html=html)
        state = self.service.practice_store.load()
        sess = state.telegram_session
        if sess is None:
            return f"No tienes una práctica abierta. Usa {fmt.code('/practicar')}."
        rec = state.runs.get(sess.run_id)
        answers = rec.draft_answers if rec else {}
        try:
            attempt = self.service.submit_attempt(sess.run_id, answers, source="telegram")
        except PonkiError as exc:
            return f"⚠️ No pude calificar la práctica: {fmt.esc(exc)}"

        pct = f"{attempt.accuracy * 100:.0f}%" if attempt.accuracy is not None else "—"
        blocks = [
            f"🎯 {fmt.b('Práctica completada')}",
            f"• Aciertos: {fmt.b(f'{attempt.correct_count}/{attempt.gradable_count}')} ({pct})\n"
            f"• Por revisar manualmente: {attempt.self_review_count} · "
            f"Sin responder: {attempt.unanswered_count}",
        ]
        missed = [i for i in attempt.items if i.verdict != "correct"]
        if missed:
            lines = [fmt.b("Para repasar")]
            for item in missed[:10]:
                warn = (
                    " (⚠️ IA falló en Moodle)"
                    if item.reference_source == "official_wrong_ai"
                    else ""
                )
                lines.append(
                    f"• P{item.question_index + 1} ({item.verdict}): "
                    f"tú={fmt.esc(item.user_display[:80])} | "
                    f"ref={fmt.esc(item.reference_display[:80])}{warn}"
                )
            blocks.append("\n".join(lines))
        else:
            blocks.append("¡Todas las preguntas calificables correctas!")
        if attempt.obsidian_note_path:
            blocks.append(fmt.i("📚 Resumen guardado en Obsidian (Universidad/Prácticas/)."))
        return "\n\n".join(blocks)

    def _pause_current(self, *, html: bool) -> str:
        fmt = Fmt(html=html)
        state = self.service.practice_store.load()
        if state.telegram_session is None:
            return "No tienes ninguna práctica activa en este momento."
        state.telegram_session = None
        self.service.practice_store.save(state)
        return (
            "⏸️ Práctica pausada (tu progreso quedó guardado).\n"
            f"Puedes retomarla cuando quieras con {fmt.code('/practicar')} o en la web."
        )

    @staticmethod
    def _resolve_item(items: list[dict[str, Any]], arg: str) -> dict[str, Any] | None:
        token = arg.strip()
        if token.isdigit():
            idx = int(token)
            if 1 <= idx <= len(items):
                return items[idx - 1]
        low = token.lower()
        for item in items:
            if str(item["run_id"]).lower().startswith(low) or str(item["quiz_id"]).lower() == low:
                return item
        return None

    @staticmethod
    def _parse_telegram_answer(question: QuizQuestionRecord, raw: str) -> PracticeAnswer | None:
        if question.question_type in (
            QuestionType.SINGLE_CHOICE,
            QuestionType.TRUE_FALSE,
            QuestionType.SELECT,
            QuestionType.MULTIPLE_CHOICE,
        ):
            tokens = [t.strip() for t in re.split(r"[\s,;]+", raw) if t.strip()]
            chosen: list[int] = []
            for tok in tokens:
                if tok.isdigit():
                    pos = int(tok)
                    if 1 <= pos <= len(question.options):
                        chosen.append(question.options[pos - 1].id)
                        continue
                if len(tok) == 1 and tok.isalpha():
                    pos = ord(tok.lower()) - ord("a") + 1
                    if 1 <= pos <= len(question.options):
                        chosen.append(question.options[pos - 1].id)
                        continue
                return None
            if not chosen:
                return None
            if question.question_type is not QuestionType.MULTIPLE_CHOICE:
                chosen = [chosen[0]]
            return PracticeAnswer(selected=sorted(set(chosen)))
        return PracticeAnswer(answer_text=raw.strip())

    async def _render_question(
        self,
        run_id: str,
        index: int,
        *,
        sender: TelegramSender | None,
        html: bool,
    ) -> str:
        fmt = Fmt(html=html)
        store = self.service._quiz_store()
        assert store is not None  # noqa: S101
        run = store.load_run(run_id)
        questions = store.load_questions(run_id)
        q = questions[index]
        ev_dir = Path(str(run["evidence_dir"])) if run and run.get("evidence_dir") else None

        if sender is not None and q.has_images:
            img_idx = 0
            for blk in q.content:
                if blk.type == "image":
                    _, raw_bytes, mime = _resolve_block_image(ev_dir, run_id, blk)
                    if raw_bytes:
                        img_idx += 1
                        ext = ".png" if (mime or "").endswith("png") else ".jpg"
                        await sender.send_document(
                            f"pregunta_{index + 1}_{img_idx}{ext}",
                            raw_bytes,
                            caption=f"Imagen de la pregunta {index + 1}/{len(questions)}",
                            mime_type=mime or "image/png",
                        )

        prompt_text = _blocks_plain_text(q.content) or "(revisa la imagen adjunta)"
        blocks = [
            f"📝 {fmt.b(f'Pregunta {index + 1} de {len(questions)}')} "
            f"{fmt.i(f'({q.question_type.value})')}",
            fmt.esc(prompt_text),
        ]
        if q.options:
            opt_lines = [
                f"{i}. {fmt.esc(_blocks_plain_text(opt.content) or f'Opción {i}')}"
                for i, opt in enumerate(q.options, 1)
            ]
            blocks.append("\n".join(opt_lines))
            hint = (
                f"Responde con {fmt.code('/responder 1,3')} (múltiple)"
                if q.question_type is QuestionType.MULTIPLE_CHOICE
                else f"Responde con {fmt.code('/responder 1')} (o letra a/b/c)"
            )
        else:
            hint = f"Responde con {fmt.code('/responder <tu respuesta>')}"
        blocks.append(
            f"{hint} · {fmt.code('/saltar')} · {fmt.code('/finalizar')} · {fmt.code('/salir')}"
        )
        return "\n\n".join(blocks)
