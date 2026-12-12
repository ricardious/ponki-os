"""Quiz metrics aggregation and human-readable summary helpers."""

from collections.abc import Sequence
from typing import Any

from ponki_contracts.quiz_eval import compute_metrics
from ponki_contracts.quizzes import (
    QuizMetricsSummary,
    QuizQuestionResultIn,
    QuizQuestionResultView,
)


def summarize_results(
    results: Sequence[QuizQuestionResultIn | QuizQuestionResultView],
    *,
    base: dict[str, Any] | None = None,
) -> QuizMetricsSummary:
    return compute_metrics(results, base=base)


def format_metrics_brief(metrics: QuizMetricsSummary) -> str:
    acc = f"{metrics.accuracy * 100:.1f}%" if metrics.accuracy is not None else "pendiente"
    score = (
        f"{metrics.total_score:g}/{metrics.max_score:g}"
        if metrics.total_score is not None and metrics.max_score is not None
        else "pendiente"
    )
    p50 = f"{metrics.p50_ms:.0f} ms" if metrics.p50_ms is not None else "—"
    p95 = f"{metrics.p95_ms:.0f} ms" if metrics.p95_ms is not None else "—"
    return (
        f"Preguntas: {metrics.answered}/{metrics.total_questions} respondidas "
        f"(omitidas: {metrics.skipped}, timeout: {metrics.timeouts}, "
        f"inválidas: {metrics.invalid})\n"
        f"Precisión: {acc} · Nota: {score} · "
        f"Calificadas: {metrics.graded_questions}/{metrics.total_questions}\n"
        f"Latencia p50: {p50} · p95: {p95} · "
        f"Imágenes: {metrics.image_count} · MCP calls: {metrics.mcp_calls}"
    )
