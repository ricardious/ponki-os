"""Durable local evidence & run persistence in SQLite WAL + per-run evidence directories."""

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ponki_contracts.benchmarks import (
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultIn,
    EvaluationStatus,
    ExecutionStatus,
)


class LocalBenchmarkStore:
    """Stores complete durable benchmark evidence locally (questions, options, images, answers).

    Survives restarts and cloud outages; enables deferred evaluation, manual grading,
    and JSON/CSV/Excel/ZIP exports without re-running exams.
    """

    def __init__(self, data_dir: Path) -> None:
        self.root_dir = data_dir / "benchmarks"
        self.db_path = self.root_dir / "benchmarks.db"
        self.root_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_runs (
                    run_id            TEXT PRIMARY KEY,
                    target_slug       TEXT NOT NULL,
                    quiz_id           TEXT NOT NULL,
                    mode              TEXT NOT NULL,
                    engine            TEXT NOT NULL,
                    provider          TEXT NOT NULL,
                    model             TEXT NOT NULL,
                    moodle_attempt_id TEXT,
                    config_json       TEXT NOT NULL,
                    execution_status  TEXT NOT NULL,
                    evaluation_status TEXT NOT NULL,
                    metrics_json      TEXT NOT NULL DEFAULT '{}',
                    evidence_dir      TEXT NOT NULL,
                    error_message     TEXT,
                    created_at        TEXT NOT NULL,
                    updated_at        TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS local_questions (
                    run_id         TEXT    NOT NULL,
                    question_id    TEXT    NOT NULL,
                    question_key   TEXT    NOT NULL,
                    question_index INTEGER NOT NULL,
                    payload_json   TEXT    NOT NULL,
                    PRIMARY KEY (run_id, question_id)
                );
                CREATE TABLE IF NOT EXISTS local_results (
                    run_id         TEXT    NOT NULL,
                    question_id    TEXT    NOT NULL,
                    question_index INTEGER NOT NULL,
                    payload_json   TEXT    NOT NULL,
                    PRIMARY KEY (run_id, question_id)
                );
                """
            )
        if self.db_path.exists():
            os.chmod(self.db_path, 0o600)

    def evidence_dir(self, run_id: str) -> Path:
        safe = "".join(c for c in run_id if c.isalnum() or c in ("-", "_"))
        path = self.root_dir / "evidence" / safe
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        return path

    def save_run(
        self,
        *,
        run_id: str,
        target_slug: str,
        quiz_id: str,
        mode: str,
        engine: str,
        provider: str,
        model: str,
        config: dict[str, Any],
        execution_status: ExecutionStatus,
        evaluation_status: EvaluationStatus,
        metrics: dict[str, Any] | None = None,
        moodle_attempt_id: str | None = None,
        error_message: str | None = None,
    ) -> Path:
        now = datetime.now(UTC).isoformat()
        ev_dir = self.evidence_dir(run_id)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_runs (
                    run_id, target_slug, quiz_id, mode, engine, provider, model,
                    moodle_attempt_id, config_json, execution_status, evaluation_status,
                    metrics_json, evidence_dir, error_message, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    moodle_attempt_id = coalesce(
                        excluded.moodle_attempt_id, local_runs.moodle_attempt_id
                    ),
                    execution_status = excluded.execution_status,
                    evaluation_status = excluded.evaluation_status,
                    metrics_json = excluded.metrics_json,
                    error_message = coalesce(excluded.error_message, local_runs.error_message),
                    updated_at = excluded.updated_at
                """,
                (
                    run_id,
                    target_slug,
                    quiz_id,
                    mode,
                    engine,
                    provider,
                    model,
                    moodle_attempt_id,
                    json.dumps(config, ensure_ascii=False),
                    execution_status.value,
                    evaluation_status.value,
                    json.dumps(metrics or {}, ensure_ascii=False),
                    str(ev_dir),
                    error_message,
                    now,
                    now,
                ),
            )
        return ev_dir

    def save_question(self, run_id: str, question: BenchmarkQuestionRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_questions (
                    run_id, question_id, question_key, question_index, payload_json
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(run_id, question_id) DO UPDATE SET
                    question_key = excluded.question_key,
                    question_index = excluded.question_index,
                    payload_json = excluded.payload_json
                """,
                (
                    run_id,
                    question.question_id,
                    question.question_key,
                    question.question_index,
                    question.model_dump_json(),
                ),
            )

    def save_result(self, run_id: str, result: BenchmarkQuestionResultIn) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_results (run_id, question_id, question_index, payload_json)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id, question_id) DO UPDATE SET
                    question_index = excluded.question_index,
                    payload_json = excluded.payload_json
                """,
                (
                    run_id,
                    result.question_id,
                    result.question_index,
                    result.model_dump_json(),
                ),
            )

    def load_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM local_runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "target_slug": row["target_slug"],
            "quiz_id": row["quiz_id"],
            "mode": row["mode"],
            "engine": row["engine"],
            "provider": row["provider"],
            "model": row["model"],
            "moodle_attempt_id": row["moodle_attempt_id"],
            "config": json.loads(row["config_json"]),
            "execution_status": row["execution_status"],
            "evaluation_status": row["evaluation_status"],
            "metrics": json.loads(row["metrics_json"]),
            "evidence_dir": row["evidence_dir"],
            "error_message": row["error_message"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_runs(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id FROM local_runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = self.load_run(str(r["run_id"]))
            if item is not None:
                out.append(item)
        return out

    def load_questions(self, run_id: str) -> list[BenchmarkQuestionRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM local_questions "
                "WHERE run_id = ? ORDER BY question_index ASC",
                (run_id,),
            ).fetchall()
        return [BenchmarkQuestionRecord.model_validate_json(r["payload_json"]) for r in rows]

    def load_results(self, run_id: str) -> list[BenchmarkQuestionResultIn]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT payload_json FROM local_results "
                "WHERE run_id = ? ORDER BY question_index ASC",
                (run_id,),
            ).fetchall()
        return [BenchmarkQuestionResultIn.model_validate_json(r["payload_json"]) for r in rows]
