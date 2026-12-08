"""Moodle AI Benchmark Engine (Direct, MCP, Browser modes + deferred evaluation)."""

from ponki_worker.benchmark.browser_runner import BrowserBenchmarkRunner
from ponki_worker.benchmark.direct_runner import DirectBenchmarkRunner, ModeRunOutcome
from ponki_worker.benchmark.dispatcher import build_benchmark_handlers, make_api_sync_callback
from ponki_worker.benchmark.errors import (
    BenchmarkCancelledError,
    BenchmarkConfigError,
    BenchmarkError,
    BenchmarkTimeoutError,
)
from ponki_worker.benchmark.evaluator import evaluate_with_answer_keys, reconcile_moodle_review
from ponki_worker.benchmark.exporter import (
    export_csv_bytes,
    export_excel_bytes,
    export_json_bytes,
    export_zip_bundle_bytes,
)
from ponki_worker.benchmark.mcp_runner import MCPBenchmarkRunner
from ponki_worker.benchmark.metrics import format_metrics_brief, summarize_results
from ponki_worker.benchmark.protocol import Answer, ContentBlock, Option, Question, QuestionResult
from ponki_worker.benchmark.runner import BenchmarkRunner
from ponki_worker.benchmark.storage import LocalBenchmarkStore
from ponki_worker.benchmark.timer import BenchmarkTimer, Deadline, QuestionTiming

__all__ = [
    "Answer",
    "BenchmarkCancelledError",
    "BenchmarkConfigError",
    "BenchmarkError",
    "BenchmarkRunner",
    "BenchmarkTimeoutError",
    "BenchmarkTimer",
    "BrowserBenchmarkRunner",
    "ContentBlock",
    "Deadline",
    "DirectBenchmarkRunner",
    "LocalBenchmarkStore",
    "MCPBenchmarkRunner",
    "ModeRunOutcome",
    "Option",
    "Question",
    "QuestionResult",
    "QuestionTiming",
    "build_benchmark_handlers",
    "evaluate_with_answer_keys",
    "export_csv_bytes",
    "export_excel_bytes",
    "export_json_bytes",
    "export_zip_bundle_bytes",
    "format_metrics_brief",
    "make_api_sync_callback",
    "reconcile_moodle_review",
    "summarize_results",
]
