"""Deferred evaluation and Moodle/manual/key-import grade reconciliation (ADR-0027)."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from ponki_contracts.benchmark_eval import (
    compute_metrics,
    derive_evaluation_status,
    grade_result_with_key,
)
from ponki_contracts.benchmarks import (
    AnswerKeyEntry,
    BenchmarkMetricsSummary,
    BenchmarkQuestionResultIn,
    EvaluationStatus,
    GradingSource,
)


def reconcile_moodle_review(
    results: Sequence[BenchmarkQuestionResultIn],
    review_data: dict[str, Any],
) -> tuple[list[BenchmarkQuestionResultIn], EvaluationStatus]:
    """Attach permitted post-close Moodle review grades to persisted question results.

    If Moodle has not published grades yet (``available: False``), preserves all
    ``correct=None, score=None`` fields and marks evaluation as ``unavailable``.
    Never counts pending questions as incorrect.
    """
    if not review_data or not review_data.get("available"):
        return list(results), EvaluationStatus.UNAVAILABLE

    q_grades: dict[str, dict[str, Any]] = dict(review_data.get("questions") or {})
    by_raw: dict[str, dict[str, Any]] = {}
    for qid, g in q_grades.items():
        raw_qid = str(g.get("raw_qid") or qid)
        by_raw[raw_qid] = g

    now = datetime.now(UTC)
    updated: list[BenchmarkQuestionResultIn] = []
    for res in results:
        grade = q_grades.get(res.question_id)
        if grade is None and ":" in res.question_id:
            grade = by_raw.get(res.question_id.split(":", 1)[1])
        if grade is None:
            updated.append(res)
            continue
        updated.append(
            res.model_copy(
                update={
                    "correct": grade.get("correct"),
                    "score": grade.get("score"),
                    "max_score": grade.get("max_score"),
                    "correct_answer": grade.get("correct_answer"),
                    "grading_source": GradingSource.MOODLE,
                    "graded_at": now,
                }
            )
        )
    status = derive_evaluation_status(updated, current=EvaluationStatus.PENDING)
    if status is EvaluationStatus.PENDING and review_data.get("raw_score") is not None:
        # Overall exam score published without per-question breakdown.
        status = EvaluationStatus.PARTIALLY_GRADED
    return updated, status


def evaluate_with_answer_keys(
    results: Sequence[BenchmarkQuestionResultIn],
    entries: Sequence[AnswerKeyEntry],
    *,
    source: GradingSource = GradingSource.KEY_IMPORT,
) -> tuple[list[BenchmarkQuestionResultIn], EvaluationStatus, BenchmarkMetricsSummary]:
    """Grade persisted results using imported answer keys (matched by stable keys)."""
    by_key = {r.question_key: r.question_id for r in results}
    by_id = {r.question_id: r.question_id for r in results}
    by_idx = {r.question_index: r.question_id for r in results}

    entry_by_qid: dict[str, AnswerKeyEntry] = {}
    for entry in entries:
        qid: str | None = None
        if entry.question_key and entry.question_key in by_key:
            qid = by_key[entry.question_key]
        elif entry.question_id and entry.question_id in by_id:
            qid = by_id[entry.question_id]
        elif entry.question_index is not None and entry.question_index in by_idx:
            qid = by_idx[entry.question_index]
        if qid:
            entry_by_qid[qid] = entry

    now = datetime.now(UTC)
    updated: list[BenchmarkQuestionResultIn] = []
    for res in results:
        key = entry_by_qid.get(res.question_id)
        if key is None:
            updated.append(res)
            continue
        correct, score, max_score, canonical = grade_result_with_key(res, key)
        updated.append(
            res.model_copy(
                update={
                    "correct": correct,
                    "score": score,
                    "max_score": max_score,
                    "correct_answer": canonical,
                    "grading_source": source,
                    "grading_note": key.note,
                    "graded_at": now,
                }
            )
        )
    eval_status = derive_evaluation_status(updated, current=EvaluationStatus.PENDING)
    metrics = compute_metrics(updated)
    return updated, eval_status, metrics
