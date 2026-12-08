"""Pure-Python deferred evaluation, partial-credit scoring and metric aggregation.

Shared between ``ponki-api`` (manual grading, answer-key import, worker sync) and
``ponki-worker`` (local benchmark execution and deferred Moodle grade sync).
Zero external dependencies beyond Pydantic (Pyodide-safe).
"""

from collections.abc import Sequence
from typing import Any

from ponki_contracts.benchmarks import (
    AnswerKeyEntry,
    BenchmarkMetricsSummary,
    BenchmarkQuestionResultIn,
    BenchmarkQuestionResultView,
    EvaluationStatus,
    ModalityMetrics,
    QuestionStatus,
    QuestionType,
)

ResultLike = BenchmarkQuestionResultIn | BenchmarkQuestionResultView


def _norm_text(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").split()).casefold()


def _parse_float(value: str | None) -> float | None:
    if value is None:
        return None
    cleaned = value.strip().replace(",", ".")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def grade_result_with_key(
    result: ResultLike,
    key: AnswerKeyEntry,
) -> tuple[bool, float, float, dict[str, Any]]:
    """Score a single persisted question result against an answer key entry.

    Returns ``(correct, score, max_score, canonical_correct_answer)``.
    Supports option_key matching (immune to Moodle option randomization),
    option_id fallback, multiple-choice partial credit, text, numeric tolerance,
    and select/matching partial credit.
    """
    max_score = float(key.max_score)
    canonical: dict[str, Any] = {
        "option_keys": list(key.correct_option_keys),
        "option_ids": list(key.correct_option_ids),
        "text": key.correct_text,
        "accepted_texts": list(key.accepted_texts),
        "numeric_value": key.numeric_value,
        "numeric_tolerance": key.numeric_tolerance,
        "fields": dict(key.correct_fields),
    }

    if result.status in (
        QuestionStatus.TIMEOUT,
        QuestionStatus.INVALID,
        QuestionStatus.ERROR,
        QuestionStatus.SKIPPED,
        QuestionStatus.UNSUPPORTED,
    ):
        return False, 0.0, max_score, canonical

    qtype = result.question_type

    if qtype in (QuestionType.SINGLE_CHOICE, QuestionType.TRUE_FALSE):
        if key.correct_option_keys and result.selected_option_keys:
            matched = set(result.selected_option_keys) == set(key.correct_option_keys)
        elif key.correct_option_ids:
            matched = set(result.selected) == set(key.correct_option_ids)
        else:
            matched = False
        return matched, max_score if matched else 0.0, max_score, canonical

    if qtype is QuestionType.MULTIPLE_CHOICE:
        if key.correct_option_keys and result.selected_option_keys:
            expected: set[Any] = set(key.correct_option_keys)
            chosen: set[Any] = set(result.selected_option_keys)
        else:
            expected = set(key.correct_option_ids)
            chosen = set(result.selected)
        if not expected:
            return False, 0.0, max_score, canonical
        if chosen == expected:
            return True, max_score, max_score, canonical
        if not key.partial_credit:
            return False, 0.0, max_score, canonical
        hits = len(chosen & expected)
        wrong = len(chosen - expected)
        ratio = max(0.0, (hits - wrong) / len(expected))
        score = round(ratio * max_score, 6)
        return score >= max_score - 1e-9, score, max_score, canonical

    if qtype is QuestionType.NUMERIC:
        expected_num = key.numeric_value
        if expected_num is None and key.correct_text is not None:
            expected_num = _parse_float(key.correct_text)
        got_num = _parse_float(result.answer_text)
        if expected_num is None or got_num is None:
            return False, 0.0, max_score, canonical
        matched = abs(got_num - expected_num) <= key.numeric_tolerance + 1e-12
        return matched, max_score if matched else 0.0, max_score, canonical

    if qtype is QuestionType.TEXT:
        accepted = [_norm_text(t) for t in key.accepted_texts if t.strip()]
        if key.correct_text is not None and key.correct_text.strip():
            accepted.append(_norm_text(key.correct_text))
        got_text = _norm_text(result.answer_text or "")
        matched = bool(got_text and got_text in accepted)
        return matched, max_score if matched else 0.0, max_score, canonical

    if qtype in (QuestionType.SELECT, QuestionType.MATCHING):
        expected_fields = {k.strip(): _norm_text(v) for k, v in key.correct_fields.items()}
        if not expected_fields:
            return False, 0.0, max_score, canonical
        got_fields = {k.strip(): _norm_text(v) for k, v in result.answer_fields.items()}
        hits = sum(1 for k, v in expected_fields.items() if got_fields.get(k) == v)
        if hits == len(expected_fields):
            return True, max_score, max_score, canonical
        if not key.partial_credit:
            return False, 0.0, max_score, canonical
        score = round((hits / len(expected_fields)) * max_score, 6)
        return False, score, max_score, canonical

    return False, 0.0, max_score, canonical


def derive_evaluation_status(
    results: Sequence[ResultLike],
    *,
    current: EvaluationStatus = EvaluationStatus.PENDING,
) -> EvaluationStatus:
    """Compute run evaluation status without ever counting ungraded rows as incorrect."""
    if not results:
        return current
    graded = sum(1 for r in results if r.correct is not None or r.score is not None)
    if graded == 0:
        return (
            EvaluationStatus.UNAVAILABLE
            if current is EvaluationStatus.UNAVAILABLE
            else EvaluationStatus.PENDING
        )
    if graded < len(results):
        return EvaluationStatus.PARTIALLY_GRADED
    return EvaluationStatus.GRADED


def _percentile(sorted_values: Sequence[float], pct: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac, 3)


def _mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 3)


def _is_partial(item: ResultLike) -> bool:
    return (
        item.score is not None
        and item.max_score is not None
        and item.max_score > 0
        and 0.0 < item.score < item.max_score - 1e-9
        and item.correct is not True
    )


def _modality_metrics(items: Sequence[ResultLike]) -> ModalityMetrics:
    total = len(items)
    if total == 0:
        return ModalityMetrics()
    answered = sum(1 for i in items if i.status is QuestionStatus.ANSWERED)
    skipped = sum(1 for i in items if i.status is QuestionStatus.SKIPPED)
    timeouts = sum(1 for i in items if i.status is QuestionStatus.TIMEOUT)
    invalid = sum(1 for i in items if i.status is QuestionStatus.INVALID)
    errors = sum(1 for i in items if i.status is QuestionStatus.ERROR)
    unsupported = sum(1 for i in items if i.status is QuestionStatus.UNSUPPORTED)

    graded_items = [i for i in items if i.correct is not None or i.score is not None]
    graded = len(graded_items)
    pending_grading = total - graded

    correct = sum(1 for i in graded_items if i.correct is True)
    partial = sum(1 for i in graded_items if _is_partial(i))
    incorrect = graded - correct - partial

    accuracy = round(correct / graded, 6) if graded > 0 else None

    scored_items = [i for i in graded_items if i.score is not None]
    total_score = (
        round(sum(float(i.score) for i in scored_items if i.score is not None), 6)
        if scored_items
        else None
    )
    max_scored = [i for i in graded_items if i.max_score is not None]
    max_score = (
        round(sum(float(i.max_score) for i in max_scored if i.max_score is not None), 6)
        if max_scored
        else None
    )

    return ModalityMetrics(
        total=total,
        answered=answered,
        graded=graded,
        pending_grading=pending_grading,
        correct=correct,
        incorrect=incorrect,
        partial=partial,
        skipped=skipped,
        timeouts=timeouts,
        invalid=invalid,
        errors=errors,
        unsupported=unsupported,
        accuracy=accuracy,
        score=total_score,
        max_score=max_score,
        avg_inference_ms=_mean([i.inference_ms for i in items]),
        avg_total_ms=_mean([i.total_ms for i in items]),
    )


def compute_metrics(
    results: Sequence[ResultLike],
    *,
    base: dict[str, Any] | None = None,
) -> BenchmarkMetricsSummary:
    """Aggregate execution + deferred evaluation metrics for a benchmark run."""
    base_data = dict(base or {})
    totals_sorted = sorted(r.total_ms for r in results)

    textual = _modality_metrics([r for r in results if not r.is_visual])
    visual = _modality_metrics([r for r in results if r.is_visual])
    overall = _modality_metrics(results)

    in_tokens_list = [r.input_tokens for r in results if r.input_tokens is not None]
    out_tokens_list = [r.output_tokens for r in results if r.output_tokens is not None]
    img_tokens_list = [r.image_tokens for r in results if r.image_tokens is not None]
    costs_list = [r.estimated_cost_usd for r in results if r.estimated_cost_usd is not None]
    cost_sources = {r.cost_source for r in results if r.cost_source}

    score_pct: float | None = None
    if overall.score is not None and overall.max_score is not None and overall.max_score > 0:
        score_pct = round(overall.score / overall.max_score, 6)

    return BenchmarkMetricsSummary(
        init_ms=base_data.get("init_ms"),
        auth_ms=base_data.get("auth_ms"),
        exam_total_ms=base_data.get("exam_total_ms"),
        avg_extraction_ms=_mean([r.extraction_ms for r in results]),
        avg_download_ms=_mean([r.download_ms for r in results]),
        avg_processing_ms=_mean([r.processing_ms for r in results]),
        avg_serialization_ms=_mean([r.serialization_ms for r in results]),
        avg_prompt_build_ms=_mean([getattr(r, "prompt_build_ms", 0.0) for r in results]),
        avg_inference_ms=_mean([r.inference_ms for r in results]),
        avg_validation_ms=_mean([getattr(r, "validation_ms", 0.0) for r in results]),
        avg_submission_ms=_mean([r.submission_ms for r in results]),
        avg_total_ms=_mean([r.total_ms for r in results]),
        p50_ms=_percentile(totals_sorted, 50.0),
        p95_ms=_percentile(totals_sorted, 95.0),
        p99_ms=_percentile(totals_sorted, 99.0),
        total_questions=overall.total,
        answered=overall.answered,
        skipped=overall.skipped,
        timeouts=overall.timeouts,
        invalid=overall.invalid,
        errors=overall.errors,
        unsupported=overall.unsupported,
        graded_questions=overall.graded,
        pending_grading_questions=overall.pending_grading,
        correct=overall.correct,
        incorrect=overall.incorrect,
        partial=overall.partial,
        accuracy=overall.accuracy,
        total_score=overall.score,
        max_score=overall.max_score,
        score_pct=score_pct,
        textual=textual,
        visual=visual,
        input_tokens=sum(in_tokens_list) if in_tokens_list else None,
        output_tokens=sum(out_tokens_list) if out_tokens_list else None,
        image_tokens=sum(img_tokens_list) if img_tokens_list else None,
        estimated_cost_usd=round(sum(costs_list), 8) if costs_list else None,
        cost_source=sorted(cost_sources)[0]
        if len(cost_sources) == 1
        else ("mixed" if cost_sources else base_data.get("cost_source")),
        mcp_calls=sum(r.mcp_calls for r in results),
        image_count=sum(r.image_count for r in results),
        image_bytes=sum(r.image_bytes for r in results),
        cache_hits=sum(r.cache_hits for r in results),
        cache_misses=sum(r.cache_misses for r in results),
        provider=base_data.get("provider") or (results[0].provider if results else None),
        model=base_data.get("model") or (results[0].model if results else None),
        mode=base_data.get("mode"),
        engine=base_data.get("engine"),
        agent_version=base_data.get("agent_version"),
        connector_version=base_data.get("connector_version"),
    )
