"""Benchmark evidence exporters: JSON, CSV, Excel (.xlsx), and ZIP bundle with images."""

import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from ponki_contracts.benchmarks import (
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultIn,
    BenchmarkQuestionResultView,
)

ResultItem = BenchmarkQuestionResultIn | BenchmarkQuestionResultView

CSV_COLUMNS: tuple[str, ...] = (
    "question_index",
    "question_id",
    "question_key",
    "question_type",
    "is_visual",
    "provider",
    "model",
    "status",
    "selected",
    "selected_option_keys",
    "answer_text",
    "answer_fields",
    "raw_response",
    "correct",
    "score",
    "max_score",
    "grading_source",
    "grading_note",
    "extraction_ms",
    "download_ms",
    "processing_ms",
    "serialization_ms",
    "prompt_build_ms",
    "inference_ms",
    "validation_ms",
    "submission_ms",
    "total_ms",
    "input_tokens",
    "output_tokens",
    "image_tokens",
    "estimated_cost_usd",
    "mcp_calls",
    "image_count",
    "image_bytes",
    "cache_hits",
    "cache_misses",
    "error_code",
    "error_message",
)


def _row_dict(item: ResultItem) -> dict[str, Any]:
    return {
        "question_index": item.question_index,
        "question_id": item.question_id,
        "question_key": item.question_key,
        "question_type": item.question_type.value,
        "is_visual": item.is_visual,
        "provider": item.provider,
        "model": item.model,
        "status": item.status.value,
        "selected": json.dumps(item.selected),
        "selected_option_keys": json.dumps(item.selected_option_keys),
        "answer_text": item.answer_text if item.answer_text is not None else "",
        "answer_fields": json.dumps(item.answer_fields, ensure_ascii=False),
        "raw_response": item.raw_response if item.raw_response is not None else "",
        "correct": "" if item.correct is None else str(item.correct),
        "score": "" if item.score is None else item.score,
        "max_score": "" if item.max_score is None else item.max_score,
        "grading_source": item.grading_source.value if item.grading_source else "",
        "grading_note": item.grading_note or "",
        "extraction_ms": round(item.extraction_ms, 3),
        "download_ms": round(item.download_ms, 3),
        "processing_ms": round(item.processing_ms, 3),
        "serialization_ms": round(item.serialization_ms, 3),
        "prompt_build_ms": round(item.prompt_build_ms, 3),
        "inference_ms": round(item.inference_ms, 3),
        "validation_ms": round(item.validation_ms, 3),
        "submission_ms": round(item.submission_ms, 3),
        "total_ms": round(item.total_ms, 3),
        "input_tokens": "" if item.input_tokens is None else item.input_tokens,
        "output_tokens": "" if item.output_tokens is None else item.output_tokens,
        "image_tokens": "" if item.image_tokens is None else item.image_tokens,
        "estimated_cost_usd": "" if item.estimated_cost_usd is None else item.estimated_cost_usd,
        "mcp_calls": item.mcp_calls,
        "image_count": item.image_count,
        "image_bytes": item.image_bytes,
        "cache_hits": item.cache_hits,
        "cache_misses": item.cache_misses,
        "error_code": item.error_code or "",
        "error_message": item.error_message or "",
    }


def export_json_bytes(
    run_meta: dict[str, Any],
    questions: Sequence[BenchmarkQuestionRecord],
    results: Sequence[ResultItem],
) -> bytes:
    payload = {
        "run": run_meta,
        "questions": [q.model_dump(mode="json") for q in questions],
        "results": [r.model_dump(mode="json") for r in results],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8")


def export_csv_bytes(results: Sequence[ResultItem]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(CSV_COLUMNS))
    writer.writeheader()
    for item in results:
        writer.writerow(_row_dict(item))
    return buf.getvalue().encode("utf-8")


def export_excel_bytes(
    run_meta: dict[str, Any],
    questions: Sequence[BenchmarkQuestionRecord],
    results: Sequence[ResultItem],
) -> bytes:
    """Export structured multi-sheet Excel (.xlsx) workbook via openpyxl."""
    wb = Workbook()

    # Sheet 1: Summary
    ws_sum = wb.active
    if ws_sum is None:
        ws_sum = wb.create_sheet("Summary")
    ws_sum.title = "Summary"
    ws_sum.append(["Field", "Value"])
    for key in (
        "run_id",
        "id",
        "target_slug",
        "quiz_id",
        "mode",
        "engine",
        "provider",
        "model",
        "execution_status",
        "evaluation_status",
        "moodle_attempt_id",
    ):
        if key in run_meta:
            ws_sum.append([key, "" if run_meta[key] is None else str(run_meta[key])])
    metrics = run_meta.get("metrics") or {}
    if isinstance(metrics, dict):
        ws_sum.append(["", ""])
        ws_sum.append(["Metric", "Value"])
        for mk, mv in metrics.items():
            if not isinstance(mv, dict):
                ws_sum.append([mk, "" if mv is None else mv])

    # Sheet 2: Results
    ws_res = wb.create_sheet("Results")
    ws_res.append(list(CSV_COLUMNS))
    for item in results:
        row = _row_dict(item)
        ws_res.append([row[col] for col in CSV_COLUMNS])

    # Sheet 3: Questions & Options (with stable keys for manual answer key authoring)
    ws_q = wb.create_sheet("Questions")
    ws_q.append(
        [
            "question_index",
            "question_id",
            "question_key",
            "question_type",
            "has_images",
            "stem_blocks",
            "options_with_keys",
        ]
    )
    for q in questions:
        ws_q.append(
            [
                q.question_index,
                q.question_id,
                q.question_key,
                q.question_type.value,
                q.has_images,
                json.dumps([b.model_dump(mode="json") for b in q.content], ensure_ascii=False),
                json.dumps([o.model_dump(mode="json") for o in q.options], ensure_ascii=False),
            ]
        )

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def export_zip_bundle_bytes(
    run_meta: dict[str, Any],
    questions: Sequence[BenchmarkQuestionRecord],
    results: Sequence[ResultItem],
    *,
    evidence_dir: Path | None = None,
) -> bytes:
    """Create a durable ZIP evidence archive with JSON, CSV, XLSX, images and SHA-256 manifest."""
    json_bytes = export_json_bytes(run_meta, questions, results)
    csv_bytes = export_csv_bytes(results)
    xlsx_bytes = export_excel_bytes(run_meta, questions, results)

    manifest: list[dict[str, Any]] = []
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname, raw in (
            ("data/benchmark.json", json_bytes),
            ("data/results.csv", csv_bytes),
            ("data/results.xlsx", xlsx_bytes),
        ):
            zf.writestr(arcname, raw)
            manifest.append(
                {
                    "path": arcname,
                    "size_bytes": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            )

        if evidence_dir is not None and evidence_dir.is_dir():
            for asset in sorted(evidence_dir.rglob("*")):
                if not asset.is_file() or asset.name.endswith(".meta.json"):
                    continue
                if asset.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
                    continue
                rel = asset.relative_to(evidence_dir).as_posix()
                arcname = f"images/{rel}"
                raw = asset.read_bytes()
                zf.writestr(arcname, raw)
                manifest.append(
                    {
                        "path": arcname,
                        "size_bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest(),
                    }
                )

        manifest_bytes = json.dumps({"files": manifest}, indent=2).encode("utf-8")
        zf.writestr("manifest.json", manifest_bytes)

    return buf.getvalue()
