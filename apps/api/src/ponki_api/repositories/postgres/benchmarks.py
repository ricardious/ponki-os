"""asyncpg implementation of ``BenchmarkRepository`` (ADR-0027)."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

import asyncpg

from ponki_api.repositories.errors import NotFoundError
from ponki_api.repositories.postgres._common import (
    as_uuid,
    db_errors,
    dump_json,
    load_json,
    opt_uuid,
)
from ponki_api.repositories.records import (
    BenchmarkAttemptRecord,
    BenchmarkEventRow,
    BenchmarkQuestionRow,
    BenchmarkResultRow,
    BenchmarkRunRecord,
    BenchmarkTargetRecord,
    BenchmarkUserDefaultsRecord,
)
from ponki_contracts.benchmarks import (
    BenchmarkEngine,
    BenchmarkEventIn,
    BenchmarkMode,
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultIn,
    EvaluationStatus,
    ExecutionStatus,
    GradingSource,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuestionStatus,
    QuestionType,
)

_TARGET_COLS = """
    id, user_id, worker_id, slug, label, account_label, base_url, allowed_hosts,
    auth_mode, is_default, connection_status, status_detail, last_verified_at,
    enabled, notes, created_at, updated_at
"""

_RUN_COLS = """
    r.id, r.user_id, r.job_id, r.target_id, t.slug AS target_slug, r.quiz_id,
    r.mode, r.engine, r.provider, r.model, r.config, r.execution_status,
    r.evaluation_status, r.progress, r.metrics, r.error_message,
    r.started_at, r.finished_at, r.graded_at, r.created_at, r.updated_at
"""


def _target_from_row(row: Mapping[str, Any]) -> BenchmarkTargetRecord:
    return BenchmarkTargetRecord(
        id=as_uuid(row["id"]),
        user_id=as_uuid(row["user_id"]),
        worker_id=opt_uuid(row["worker_id"]),
        slug=row["slug"],
        label=row["label"],
        account_label=row["account_label"],
        base_url=row["base_url"],
        allowed_hosts=list(load_json(row["allowed_hosts"]) or []),
        auth_mode=MoodleAuthMode(row["auth_mode"]),
        is_default=bool(row["is_default"]),
        connection_status=MoodleConnectionStatus(row["connection_status"]),
        status_detail=row["status_detail"],
        last_verified_at=row["last_verified_at"],
        enabled=bool(row["enabled"]),
        notes=row["notes"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _run_from_row(row: Mapping[str, Any]) -> BenchmarkRunRecord:
    return BenchmarkRunRecord(
        id=as_uuid(row["id"]),
        user_id=as_uuid(row["user_id"]),
        job_id=opt_uuid(row["job_id"]),
        target_id=as_uuid(row["target_id"]),
        target_slug=row["target_slug"],
        quiz_id=row["quiz_id"],
        mode=BenchmarkMode(row["mode"]),
        engine=BenchmarkEngine(row["engine"]),
        provider=row["provider"],
        model=row["model"],
        config=dict(load_json(row["config"]) or {}),
        execution_status=ExecutionStatus(row["execution_status"]),
        evaluation_status=EvaluationStatus(row["evaluation_status"]),
        progress=dict(load_json(row["progress"]) or {}),
        metrics=dict(load_json(row["metrics"]) or {}),
        error_message=row["error_message"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        graded_at=row["graded_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _attempt_from_row(row: Mapping[str, Any]) -> BenchmarkAttemptRecord:
    return BenchmarkAttemptRecord(
        id=as_uuid(row["id"]),
        run_id=as_uuid(row["run_id"]),
        attempt_number=int(row["attempt_number"]),
        moodle_attempt_id=row["moodle_attempt_id"],
        execution_status=ExecutionStatus(row["execution_status"]),
        evaluation_status=EvaluationStatus(row["evaluation_status"]),
        raw_score=row["raw_score"],
        max_score=row["max_score"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        graded_at=row["graded_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _question_from_row(row: Mapping[str, Any]) -> BenchmarkQuestionRow:
    return BenchmarkQuestionRow(
        id=as_uuid(row["id"]),
        run_id=as_uuid(row["run_id"]),
        attempt_id=opt_uuid(row["attempt_id"]),
        question_id=row["question_id"],
        question_key=row["question_key"],
        question_index=int(row["question_index"]),
        question_type=QuestionType(row["question_type"]),
        content=list(load_json(row["content"]) or []),
        options=list(load_json(row["options"]) or []),
        has_images=bool(row["has_images"]),
        remaining_ms=row["remaining_ms"],
        metadata=dict(load_json(row["metadata"]) or {}),
        created_at=row["created_at"],
    )


def _result_from_row(row: Mapping[str, Any]) -> BenchmarkResultRow:
    gs = row["grading_source"]
    return BenchmarkResultRow(
        id=as_uuid(row["id"]),
        run_id=as_uuid(row["run_id"]),
        attempt_id=opt_uuid(row["attempt_id"]),
        question_id=row["question_id"],
        question_key=row["question_key"],
        question_index=int(row["question_index"]),
        question_type=QuestionType(row["question_type"]),
        is_visual=bool(row["is_visual"]),
        provider=row["provider"],
        model=row["model"],
        raw_response=row["raw_response"],
        selected=list(load_json(row["selected"]) or []),
        selected_option_keys=list(load_json(row["selected_option_keys"]) or []),
        answer_text=row["answer_text"],
        answer_fields=dict(load_json(row["answer_fields"]) or {}),
        extraction_ms=float(row["extraction_ms"]),
        download_ms=float(row["download_ms"]),
        processing_ms=float(row["processing_ms"]),
        serialization_ms=float(row["serialization_ms"]),
        prompt_build_ms=float(row["prompt_build_ms"]),
        inference_ms=float(row["inference_ms"]),
        validation_ms=float(row["validation_ms"]),
        submission_ms=float(row["submission_ms"]),
        total_ms=float(row["total_ms"]),
        status=QuestionStatus(row["status"]),
        error_code=row["error_code"],
        error_message=row["error_message"],
        input_tokens=row["input_tokens"],
        output_tokens=row["output_tokens"],
        image_tokens=row["image_tokens"],
        estimated_cost_usd=row["estimated_cost_usd"],
        cost_source=row["cost_source"],
        mcp_calls=int(row["mcp_calls"]),
        image_count=int(row["image_count"]),
        image_bytes=int(row["image_bytes"]),
        cache_hits=int(row["cache_hits"]),
        cache_misses=int(row["cache_misses"]),
        correct=row["correct"],
        score=row["score"],
        max_score=row["max_score"],
        correct_answer=load_json(row["correct_answer"]),
        grading_source=GradingSource(gs) if gs else None,
        grading_note=row["grading_note"],
        graded_at=row["graded_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _event_from_row(row: Mapping[str, Any]) -> BenchmarkEventRow:
    return BenchmarkEventRow(
        id=as_uuid(row["id"]),
        run_id=as_uuid(row["run_id"]),
        event_uid=row["event_uid"],
        event_type=row["event_type"],
        payload=dict(load_json(row["payload"]) or {}),
        created_at=row["created_at"],
    )


class PostgresBenchmarkRepository:
    def __init__(self, conn: asyncpg.Connection) -> None:
        self._conn = conn

    async def upsert_target(
        self,
        *,
        user_id: UUID,
        slug: str,
        label: str,
        base_url: str,
        allowed_hosts: list[str],
        auth_mode: MoodleAuthMode,
        enabled: bool,
        notes: str | None,
        worker_id: UUID | None = None,
        account_label: str | None = None,
        is_default: bool = False,
    ) -> BenchmarkTargetRecord:
        sql = f"""
        INSERT INTO benchmark_targets (
            user_id, worker_id, slug, label, account_label, base_url, allowed_hosts,
            auth_mode, is_default, enabled, notes
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9, $10, $11)
        ON CONFLICT (user_id, slug) DO UPDATE
        SET worker_id = EXCLUDED.worker_id,
            label = EXCLUDED.label,
            account_label = EXCLUDED.account_label,
            base_url = EXCLUDED.base_url,
            allowed_hosts = EXCLUDED.allowed_hosts,
            auth_mode = EXCLUDED.auth_mode,
            is_default = EXCLUDED.is_default,
            enabled = EXCLUDED.enabled,
            notes = EXCLUDED.notes,
            updated_at = now()
        RETURNING {_TARGET_COLS}
        """  # noqa: S608
        async with db_errors(), self._conn.transaction():
            if is_default:
                await self._conn.execute(
                    "UPDATE benchmark_targets SET is_default = false, updated_at = now() "
                    "WHERE user_id = $1 AND base_url = $2 AND slug <> $3 AND is_default = true",
                    user_id,
                    base_url,
                    slug,
                )
            row = await self._conn.fetchrow(
                sql,
                user_id,
                worker_id,
                slug,
                label,
                account_label,
                base_url,
                dump_json(allowed_hosts),
                auth_mode.value,
                is_default,
                enabled,
                notes,
            )
        if row is None:
            raise RuntimeError("upsert_target returned no row")
        return _target_from_row(row)

    async def update_target_status(
        self,
        slug: str,
        *,
        user_id: UUID,
        connection_status: MoodleConnectionStatus,
        status_detail: str | None,
        last_verified_at: datetime | None,
    ) -> BenchmarkTargetRecord:
        sql = f"""
        UPDATE benchmark_targets
        SET connection_status = $3,
            status_detail = $4,
            last_verified_at = COALESCE($5, last_verified_at),
            updated_at = now()
        WHERE user_id = $1 AND slug = $2
        RETURNING {_TARGET_COLS}
        """  # noqa: S608
        async with db_errors():
            row = await self._conn.fetchrow(
                sql, user_id, slug, connection_status.value, status_detail, last_verified_at
            )
        if row is None:
            raise NotFoundError(f"benchmark target {slug!r} not found")
        return _target_from_row(row)

    async def get_target_by_slug(self, slug: str, *, user_id: UUID) -> BenchmarkTargetRecord | None:
        sql = f"SELECT {_TARGET_COLS} FROM benchmark_targets WHERE user_id = $1 AND slug = $2"  # noqa: S608
        async with db_errors():
            row = await self._conn.fetchrow(sql, user_id, slug)
        return None if row is None else _target_from_row(row)

    async def list_targets(self, *, user_id: UUID) -> Sequence[BenchmarkTargetRecord]:
        sql = f"SELECT {_TARGET_COLS} FROM benchmark_targets WHERE user_id = $1 ORDER BY slug ASC"  # noqa: S608
        async with db_errors():
            rows = await self._conn.fetch(sql, user_id)
        return [_target_from_row(r) for r in rows]

    async def get_user_defaults(self, *, user_id: UUID) -> BenchmarkUserDefaultsRecord | None:
        sql = """
        SELECT user_id, default_target, mode, engine, provider, model, config, updated_at
        FROM benchmark_user_defaults
        WHERE user_id = $1
        """
        async with db_errors():
            row = await self._conn.fetchrow(sql, user_id)
        if row is None:
            return None
        return BenchmarkUserDefaultsRecord(
            user_id=as_uuid(row["user_id"]),
            default_target=row["default_target"],
            mode=BenchmarkMode(row["mode"]),
            engine=BenchmarkEngine(row["engine"]),
            provider=row["provider"],
            model=row["model"],
            config=dict(load_json(row["config"]) or {}),
            updated_at=row["updated_at"],
        )

    async def upsert_user_defaults(
        self,
        *,
        user_id: UUID,
        default_target: str | None,
        mode: BenchmarkMode,
        engine: BenchmarkEngine,
        provider: str,
        model: str,
        config: dict[str, Any],
    ) -> BenchmarkUserDefaultsRecord:
        sql = """
        INSERT INTO benchmark_user_defaults (
            user_id, default_target, mode, engine, provider, model, config
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
        ON CONFLICT (user_id) DO UPDATE
        SET default_target = EXCLUDED.default_target,
            mode = EXCLUDED.mode,
            engine = EXCLUDED.engine,
            provider = EXCLUDED.provider,
            model = EXCLUDED.model,
            config = EXCLUDED.config,
            updated_at = now()
        RETURNING user_id, default_target, mode, engine, provider, model, config, updated_at
        """
        async with db_errors():
            row = await self._conn.fetchrow(
                sql,
                user_id,
                default_target,
                mode.value,
                engine.value,
                provider,
                model,
                dump_json(config),
            )
        if row is None:
            raise RuntimeError("upsert_user_defaults returned no row")
        return BenchmarkUserDefaultsRecord(
            user_id=as_uuid(row["user_id"]),
            default_target=row["default_target"],
            mode=BenchmarkMode(row["mode"]),
            engine=BenchmarkEngine(row["engine"]),
            provider=row["provider"],
            model=row["model"],
            config=dict(load_json(row["config"]) or {}),
            updated_at=row["updated_at"],
        )

    async def find_run_by_moodle_attempt(
        self,
        *,
        user_id: UUID,
        target_id: UUID,
        moodle_attempt_id: str,
    ) -> BenchmarkRunRecord | None:
        sql = f"""
        SELECT {_RUN_COLS}
        FROM benchmark_runs r
        JOIN benchmark_targets t ON t.id = r.target_id
        LEFT JOIN benchmark_attempts a ON a.run_id = r.id
        WHERE r.user_id = $1
          AND r.target_id = $2
          AND (
              a.moodle_attempt_id = $3
              OR r.config->>'requested_attempt_id' = $3
          )
        ORDER BY r.created_at DESC, r.id DESC
        LIMIT 1
        """  # noqa: S608
        async with db_errors():
            row = await self._conn.fetchrow(sql, user_id, target_id, moodle_attempt_id)
        return None if row is None else _run_from_row(row)

    async def create_run(
        self,
        *,
        user_id: UUID,
        target_id: UUID,
        target_slug: str,
        quiz_id: str,
        mode: BenchmarkMode,
        engine: BenchmarkEngine,
        provider: str,
        model: str,
        config: dict[str, Any],
        job_id: UUID | None = None,
    ) -> BenchmarkRunRecord:
        sql = """
        INSERT INTO benchmark_runs (
            user_id, job_id, target_id, quiz_id, mode, engine, provider, model, config
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
        RETURNING id
        """
        async with db_errors():
            run_id = await self._conn.fetchval(
                sql,
                user_id,
                job_id,
                target_id,
                quiz_id,
                mode.value,
                engine.value,
                provider,
                model,
                dump_json(config),
            )
            record = await self.get_run(as_uuid(run_id), user_id=user_id)
        if record is None:
            raise RuntimeError("benchmark run disappeared after insert")
        return record

    async def attach_job(self, run_id: UUID, *, user_id: UUID, job_id: UUID) -> BenchmarkRunRecord:
        async with db_errors():
            updated = await self._conn.fetchval(
                "UPDATE benchmark_runs SET job_id = $3, updated_at = now() "
                "WHERE id = $1 AND user_id = $2 RETURNING id",
                run_id,
                user_id,
                job_id,
            )
            if updated is None:
                raise NotFoundError("benchmark run not found")
            record = await self.get_run(run_id, user_id=user_id)
        if record is None:
            raise NotFoundError("benchmark run not found")
        return record

    async def get_run(self, run_id: UUID, *, user_id: UUID) -> BenchmarkRunRecord | None:
        sql = f"""
        SELECT {_RUN_COLS}
        FROM benchmark_runs r
        JOIN benchmark_targets t ON t.id = r.target_id
        WHERE r.id = $1 AND r.user_id = $2
        """  # noqa: S608
        async with db_errors():
            row = await self._conn.fetchrow(sql, run_id, user_id)
        return None if row is None else _run_from_row(row)

    async def list_runs(
        self,
        *,
        user_id: UUID,
        target_slug: str | None = None,
        quiz_id: str | None = None,
        mode: BenchmarkMode | None = None,
        provider: str | None = None,
        execution_status: ExecutionStatus | None = None,
        evaluation_status: EvaluationStatus | None = None,
        limit: int = 50,
    ) -> Sequence[BenchmarkRunRecord]:
        sql = f"""
        SELECT {_RUN_COLS}
        FROM benchmark_runs r
        JOIN benchmark_targets t ON t.id = r.target_id
        WHERE r.user_id = $1
          AND ($2::text IS NULL OR t.slug = $2)
          AND ($3::text IS NULL OR r.quiz_id = $3)
          AND ($4::text IS NULL OR r.mode = $4)
          AND ($5::text IS NULL OR r.provider = $5)
          AND ($6::text IS NULL OR r.execution_status = $6)
          AND ($7::text IS NULL OR r.evaluation_status = $7)
        ORDER BY r.created_at DESC, r.id DESC
        LIMIT $8
        """  # noqa: S608
        async with db_errors():
            rows = await self._conn.fetch(
                sql,
                user_id,
                target_slug,
                quiz_id,
                mode.value if mode else None,
                provider,
                execution_status.value if execution_status else None,
                evaluation_status.value if evaluation_status else None,
                max(1, min(limit, 200)),
            )
        return [_run_from_row(r) for r in rows]

    async def cancel_run(
        self, run_id: UUID, *, user_id: UUID, reason: str | None
    ) -> BenchmarkRunRecord:
        async with db_errors(), self._conn.transaction():
            row = await self._conn.fetchrow(
                "SELECT execution_status FROM benchmark_runs "
                "WHERE id = $1 AND user_id = $2 FOR UPDATE",
                run_id,
                user_id,
            )
            if row is None:
                raise NotFoundError("benchmark run not found")
            if row["execution_status"] in ("pending", "running"):
                await self._conn.execute(
                    """
                    UPDATE benchmark_runs
                    SET execution_status = 'cancelled',
                        error_message = coalesce($3, error_message),
                        finished_at = coalesce(finished_at, now()),
                        updated_at = now()
                    WHERE id = $1 AND user_id = $2
                    """,
                    run_id,
                    user_id,
                    reason,
                )
            record = await self.get_run(run_id, user_id=user_id)
        if record is None:
            raise NotFoundError("benchmark run not found")
        return record

    async def _require_owned_run(self, run_id: UUID, *, user_id: UUID) -> None:
        exists = await self._conn.fetchval(
            "SELECT 1 FROM benchmark_runs WHERE id = $1 AND user_id = $2", run_id, user_id
        )
        if not exists:
            raise NotFoundError("benchmark run not found")

    async def list_attempts(
        self, run_id: UUID, *, user_id: UUID
    ) -> Sequence[BenchmarkAttemptRecord]:
        async with db_errors():
            await self._require_owned_run(run_id, user_id=user_id)
            rows = await self._conn.fetch(
                "SELECT * FROM benchmark_attempts WHERE run_id = $1 ORDER BY attempt_number ASC",
                run_id,
            )
        return [_attempt_from_row(r) for r in rows]

    async def list_questions(
        self, run_id: UUID, *, user_id: UUID
    ) -> Sequence[BenchmarkQuestionRow]:
        async with db_errors():
            await self._require_owned_run(run_id, user_id=user_id)
            rows = await self._conn.fetch(
                "SELECT * FROM benchmark_questions WHERE run_id = $1 ORDER BY question_index ASC",
                run_id,
            )
        return [_question_from_row(r) for r in rows]

    async def list_results(self, run_id: UUID, *, user_id: UUID) -> Sequence[BenchmarkResultRow]:
        async with db_errors():
            await self._require_owned_run(run_id, user_id=user_id)
            rows = await self._conn.fetch(
                "SELECT * FROM benchmark_results WHERE run_id = $1 ORDER BY question_index ASC",
                run_id,
            )
        return [_result_from_row(r) for r in rows]

    async def list_events(
        self, run_id: UUID, *, user_id: UUID, limit: int = 200
    ) -> Sequence[BenchmarkEventRow]:
        async with db_errors():
            await self._require_owned_run(run_id, user_id=user_id)
            rows = await self._conn.fetch(
                "SELECT * FROM benchmark_events WHERE run_id = $1 "
                "ORDER BY created_at ASC, id ASC LIMIT $2",
                run_id,
                max(1, min(limit, 500)),
            )
        return [_event_from_row(r) for r in rows]

    async def worker_sync(
        self,
        run_id: UUID,
        *,
        user_id: UUID,
        attempt_number: int,
        moodle_attempt_id: str | None,
        execution_status: ExecutionStatus | None,
        evaluation_status: EvaluationStatus | None,
        progress: dict[str, Any] | None,
        metrics: dict[str, Any] | None,
        error_message: str | None,
        questions: Sequence[BenchmarkQuestionRecord],
        results: Sequence[BenchmarkQuestionResultIn],
        events: Sequence[BenchmarkEventIn],
        raw_score: float | None,
        max_score: float | None,
    ) -> tuple[BenchmarkRunRecord, int, int, int]:
        async with db_errors(), self._conn.transaction():
            run_row = await self._conn.fetchrow(
                "SELECT execution_status, evaluation_status FROM benchmark_runs "
                "WHERE id = $1 AND user_id = $2 FOR UPDATE",
                run_id,
                user_id,
            )
            if run_row is None:
                raise NotFoundError("benchmark run not found")

            cur_exec = ExecutionStatus(run_row["execution_status"])
            cur_eval = EvaluationStatus(run_row["evaluation_status"])
            next_exec = execution_status or cur_exec
            next_eval = evaluation_status or cur_eval

            attempt_id = await self._conn.fetchval(
                """
                INSERT INTO benchmark_attempts (
                    run_id, attempt_number, moodle_attempt_id, execution_status,
                    evaluation_status, raw_score, max_score, started_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, now())
                ON CONFLICT (run_id, attempt_number) DO UPDATE
                SET moodle_attempt_id = coalesce(
                        EXCLUDED.moodle_attempt_id,
                        benchmark_attempts.moodle_attempt_id
                    ),
                    execution_status = EXCLUDED.execution_status,
                    evaluation_status = EXCLUDED.evaluation_status,
                    raw_score = coalesce(EXCLUDED.raw_score, benchmark_attempts.raw_score),
                    max_score = coalesce(EXCLUDED.max_score, benchmark_attempts.max_score),
                    finished_at = CASE
                        WHEN EXCLUDED.execution_status IN (
                            'completed', 'partially_completed', 'failed', 'cancelled'
                        )
                        THEN coalesce(benchmark_attempts.finished_at, now())
                        ELSE benchmark_attempts.finished_at
                    END,
                    graded_at = CASE
                        WHEN EXCLUDED.evaluation_status IN ('partially_graded', 'graded')
                        THEN now()
                        ELSE benchmark_attempts.graded_at
                    END,
                    updated_at = now()
                RETURNING id
                """,
                run_id,
                attempt_number,
                moodle_attempt_id,
                next_exec.value,
                next_eval.value,
                raw_score,
                max_score,
            )
            attempt_uuid = as_uuid(attempt_id)

            q_count = 0
            for q in questions:
                await self._conn.execute(
                    """
                    INSERT INTO benchmark_questions (
                        run_id, attempt_id, question_id, question_key, question_index,
                        question_type, content, options, has_images, remaining_ms, metadata
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9, $10, $11::jsonb)
                    ON CONFLICT (run_id, question_id) DO UPDATE
                    SET attempt_id = coalesce(EXCLUDED.attempt_id, benchmark_questions.attempt_id),
                        question_key = EXCLUDED.question_key,
                        question_index = EXCLUDED.question_index,
                        question_type = EXCLUDED.question_type,
                        content = EXCLUDED.content,
                        options = EXCLUDED.options,
                        has_images = EXCLUDED.has_images,
                        remaining_ms = EXCLUDED.remaining_ms,
                        metadata = EXCLUDED.metadata
                    """,
                    run_id,
                    attempt_uuid,
                    q.question_id,
                    q.question_key,
                    q.question_index,
                    q.question_type.value,
                    dump_json([b.model_dump(mode="json") for b in q.content]),
                    dump_json([o.model_dump(mode="json") for o in q.options]),
                    q.has_images,
                    q.remaining_ms,
                    dump_json(q.metadata),
                )
                q_count += 1

            r_count = 0
            for res in results:
                await self._conn.execute(
                    """
                    INSERT INTO benchmark_results (
                        run_id, attempt_id, question_id, question_key, question_index,
                        question_type, is_visual, provider, model, raw_response,
                        selected, selected_option_keys, answer_text, answer_fields,
                        extraction_ms, download_ms, processing_ms, serialization_ms,
                        prompt_build_ms, inference_ms, validation_ms, submission_ms, total_ms,
                        status, error_code, error_message, input_tokens, output_tokens,
                        image_tokens, estimated_cost_usd, cost_source, mcp_calls, image_count,
                        image_bytes, cache_hits, cache_misses, correct, score, max_score,
                        correct_answer, grading_source, grading_note, graded_at
                    )
                    VALUES (
                        $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
                        $11::jsonb, $12::jsonb, $13, $14::jsonb,
                        $15, $16, $17, $18, $19, $20, $21, $22, $23, $24, $25, $26,
                        $27, $28, $29, $30, $31, $32, $33, $34, $35, $36,
                        $37, $38, $39, $40::jsonb, $41, $42, $43
                    )
                    ON CONFLICT (run_id, question_id) DO UPDATE
                    SET attempt_id = coalesce(EXCLUDED.attempt_id, benchmark_results.attempt_id),
                        raw_response = coalesce(
                            EXCLUDED.raw_response, benchmark_results.raw_response
                        ),
                        selected = EXCLUDED.selected,
                        selected_option_keys = EXCLUDED.selected_option_keys,
                        answer_text = coalesce(EXCLUDED.answer_text, benchmark_results.answer_text),
                        answer_fields = EXCLUDED.answer_fields,
                        extraction_ms = EXCLUDED.extraction_ms,
                        download_ms = EXCLUDED.download_ms,
                        processing_ms = EXCLUDED.processing_ms,
                        serialization_ms = EXCLUDED.serialization_ms,
                        prompt_build_ms = EXCLUDED.prompt_build_ms,
                        inference_ms = EXCLUDED.inference_ms,
                        validation_ms = EXCLUDED.validation_ms,
                        submission_ms = EXCLUDED.submission_ms,
                        total_ms = EXCLUDED.total_ms,
                        status = EXCLUDED.status,
                        error_code = EXCLUDED.error_code,
                        error_message = EXCLUDED.error_message,
                        input_tokens = coalesce(
                            EXCLUDED.input_tokens, benchmark_results.input_tokens
                        ),
                        output_tokens = coalesce(
                            EXCLUDED.output_tokens, benchmark_results.output_tokens
                        ),
                        image_tokens = coalesce(
                            EXCLUDED.image_tokens, benchmark_results.image_tokens
                        ),
                        estimated_cost_usd = coalesce(
                            EXCLUDED.estimated_cost_usd, benchmark_results.estimated_cost_usd
                        ),
                        cost_source = coalesce(EXCLUDED.cost_source, benchmark_results.cost_source),
                        mcp_calls = EXCLUDED.mcp_calls,
                        image_count = EXCLUDED.image_count,
                        image_bytes = EXCLUDED.image_bytes,
                        cache_hits = EXCLUDED.cache_hits,
                        cache_misses = EXCLUDED.cache_misses,
                        correct = coalesce(EXCLUDED.correct, benchmark_results.correct),
                        score = coalesce(EXCLUDED.score, benchmark_results.score),
                        max_score = coalesce(EXCLUDED.max_score, benchmark_results.max_score),
                        correct_answer = coalesce(
                            EXCLUDED.correct_answer, benchmark_results.correct_answer
                        ),
                        grading_source = coalesce(
                            EXCLUDED.grading_source, benchmark_results.grading_source
                        ),
                        grading_note = coalesce(
                            EXCLUDED.grading_note, benchmark_results.grading_note
                        ),
                        graded_at = coalesce(EXCLUDED.graded_at, benchmark_results.graded_at),
                        updated_at = now()
                    """,
                    run_id,
                    attempt_uuid,
                    res.question_id,
                    res.question_key,
                    res.question_index,
                    res.question_type.value,
                    res.is_visual,
                    res.provider,
                    res.model,
                    res.raw_response,
                    dump_json(res.selected),
                    dump_json(res.selected_option_keys),
                    res.answer_text,
                    dump_json(res.answer_fields),
                    res.extraction_ms,
                    res.download_ms,
                    res.processing_ms,
                    res.serialization_ms,
                    res.prompt_build_ms,
                    res.inference_ms,
                    res.validation_ms,
                    res.submission_ms,
                    res.total_ms,
                    res.status.value,
                    res.error_code,
                    res.error_message,
                    res.input_tokens,
                    res.output_tokens,
                    res.image_tokens,
                    res.estimated_cost_usd,
                    res.cost_source,
                    res.mcp_calls,
                    res.image_count,
                    res.image_bytes,
                    res.cache_hits,
                    res.cache_misses,
                    res.correct,
                    res.score,
                    res.max_score,
                    dump_json(res.correct_answer) if res.correct_answer is not None else None,
                    res.grading_source.value if res.grading_source else None,
                    res.grading_note,
                    res.graded_at,
                )
                r_count += 1

            e_count = 0
            for ev in events:
                inserted = await self._conn.fetchval(
                    """
                    INSERT INTO benchmark_events (
                        run_id, event_uid, event_type, payload, created_at
                    )
                    VALUES ($1, $2, $3, $4::jsonb, coalesce($5::timestamptz, now()))
                    ON CONFLICT (run_id, event_uid) DO NOTHING
                    RETURNING id
                    """,
                    run_id,
                    ev.event_uid,
                    ev.event_type,
                    dump_json(ev.payload),
                    ev.occurred_at,
                )
                if inserted is not None:
                    e_count += 1

            await self._conn.execute(
                """
                UPDATE benchmark_runs
                SET execution_status = $3,
                    evaluation_status = $4,
                    progress = coalesce($5::jsonb, progress),
                    metrics = coalesce($6::jsonb, metrics),
                    error_message = coalesce($7, error_message),
                    started_at = CASE
                        WHEN $3 = 'running' THEN coalesce(started_at, now())
                        ELSE started_at
                    END,
                    finished_at = CASE
                        WHEN $3 IN ('completed', 'partially_completed', 'failed', 'cancelled')
                        THEN coalesce(finished_at, now())
                        ELSE finished_at
                    END,
                    graded_at = CASE
                        WHEN $4 IN ('partially_graded', 'graded') THEN now()
                        ELSE graded_at
                    END,
                    updated_at = now()
                WHERE id = $1 AND user_id = $2
                """,
                run_id,
                user_id,
                next_exec.value,
                next_eval.value,
                dump_json(progress) if progress is not None else None,
                dump_json(metrics) if metrics is not None else None,
                error_message,
            )
            record = await self.get_run(run_id, user_id=user_id)
        if record is None:
            raise NotFoundError("benchmark run not found")
        return record, q_count, r_count, e_count

    async def apply_grades(
        self,
        run_id: UUID,
        *,
        user_id: UUID,
        updates: Sequence[dict[str, Any]],
        source: GradingSource,
        evaluation_status: EvaluationStatus,
        metrics: dict[str, Any],
    ) -> BenchmarkRunRecord:
        async with db_errors(), self._conn.transaction():
            await self._require_owned_run(run_id, user_id=user_id)
            for item in updates:
                await self._conn.execute(
                    """
                    UPDATE benchmark_results
                    SET correct = $3,
                        score = $4,
                        max_score = coalesce($5, max_score),
                        correct_answer = coalesce($6::jsonb, correct_answer),
                        grading_source = $7,
                        grading_note = coalesce($8, grading_note),
                        graded_at = now(),
                        updated_at = now()
                    WHERE run_id = $1 AND question_id = $2
                    """,
                    run_id,
                    item["question_id"],
                    item["correct"],
                    item["score"],
                    item.get("max_score"),
                    dump_json(item["correct_answer"])
                    if item.get("correct_answer") is not None
                    else None,
                    source.value,
                    item.get("note"),
                )
            await self._conn.execute(
                """
                UPDATE benchmark_runs
                SET evaluation_status = $3,
                    metrics = $4::jsonb,
                    graded_at = CASE
                        WHEN $3 IN ('partially_graded', 'graded') THEN now()
                        ELSE graded_at
                    END,
                    updated_at = now()
                WHERE id = $1 AND user_id = $2
                """,
                run_id,
                user_id,
                evaluation_status.value,
                dump_json(metrics),
            )
            record = await self.get_run(run_id, user_id=user_id)
        if record is None:
            raise NotFoundError("benchmark run not found")
        return record
