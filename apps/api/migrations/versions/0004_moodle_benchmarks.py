"""Moodle AI Benchmark Engine schema with deferred evaluation (ADR-0027).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-06

Reuses ``jobs`` for worker scheduling and leases. Stores authorized lab targets (never raw
Moodle credentials), benchmark runs with independent ``execution_status`` and
``evaluation_status``, attempts, full persisted question snapshots (including stable keys
for Moodle option randomization), per-question answers/timings/nullable grading, and
append-only ``benchmark_events`` for idempotent outbox synchronization.
"""

import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

CAPS_V2 = '\'["echo", "agent_codex", "agent_opencode"]\'::jsonb'
CAPS_V4 = '\'["echo", "agent_codex", "agent_opencode", "benchmark_moodle"]\'::jsonb'

TYPES_V2 = "'echo', 'agent_codex', 'agent_opencode'"
TYPES_V4 = (
    "'echo', 'agent_codex', 'agent_opencode', 'benchmark.moodle', 'benchmark.moodle.sync_grades'"
)

EXEC_STATUSES = "'pending', 'running', 'completed', 'partially_completed', 'failed', 'cancelled'"
EVAL_STATUSES = "'pending', 'partially_graded', 'graded', 'unavailable'"
AUTH_MODES = "'credentials', 'persistent_session', 'api_token'"
CONNECTION_STATUSES = (
    "'connected', 'disconnected', 'session_expired', 'authentication_required', "
    "'awaiting_manual_auth', 'access_denied', 'quiz_unavailable'"
)
QUESTION_TYPES = (
    "'single_choice', 'multiple_choice', 'true_false', 'text', 'numeric', "
    "'select', 'matching', 'unsupported'"
)
QUESTION_STATUSES = "'answered', 'timeout', 'invalid', 'error', 'skipped', 'unsupported'"

MUTABLE_TABLES = (
    "benchmark_targets",
    "benchmark_user_defaults",
    "benchmark_runs",
    "benchmark_attempts",
    "benchmark_questions",
    "benchmark_results",
)
ALL_TABLES = (*MUTABLE_TABLES, "benchmark_events")


def _replace_check(table: str, name: str, expression: str) -> list[str]:
    return [
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
        f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})",
    ]


def _job_checks(*, caps: str, types: str) -> list[str]:
    return [
        *_replace_check(
            "workers",
            "workers_capabilities_valid",
            "jsonb_typeof(capabilities) = 'array' AND jsonb_array_length(capabilities) >= 1 "
            f"AND capabilities <@ {caps}",
        ),
        *_replace_check("jobs", "jobs_type_valid", f"type IN ({types})"),
        *_replace_check(
            "jobs",
            "jobs_required_capabilities_valid",
            f"jsonb_typeof(required_capabilities) = 'array' AND required_capabilities <@ {caps}",
        ),
    ]


UPGRADE_SQL = [
    *_job_checks(caps=CAPS_V4, types=TYPES_V4),
    f"""
    CREATE TABLE benchmark_targets (
        id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id           uuid        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        worker_id         uuid        REFERENCES workers (id) ON DELETE SET NULL,
        slug              text        NOT NULL,
        label             text        NOT NULL,
        account_label     text,
        base_url          text        NOT NULL,
        allowed_hosts     jsonb       NOT NULL DEFAULT '[]'::jsonb,
        auth_mode         text        NOT NULL DEFAULT 'persistent_session',
        is_default        boolean     NOT NULL DEFAULT false,
        connection_status text        NOT NULL DEFAULT 'disconnected',
        status_detail     text,
        last_verified_at  timestamptz,
        enabled           boolean     NOT NULL DEFAULT true,
        notes             text,
        created_at        timestamptz NOT NULL DEFAULT now(),
        updated_at        timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_targets_slug_format CHECK (slug ~ '^[a-z0-9][a-z0-9_\\-]{{0,63}}$'),
        CONSTRAINT benchmark_targets_label_len CHECK (char_length(label) BETWEEN 1 AND 120),
        CONSTRAINT benchmark_targets_url_len CHECK (char_length(base_url) BETWEEN 8 AND 500),
        CONSTRAINT benchmark_targets_hosts_array CHECK (jsonb_typeof(allowed_hosts) = 'array'),
        CONSTRAINT benchmark_targets_auth_mode CHECK (auth_mode IN ({AUTH_MODES})),
        CONSTRAINT benchmark_targets_conn_status CHECK (
            connection_status IN ({CONNECTION_STATUSES})
        ),
        CONSTRAINT benchmark_targets_user_slug_key UNIQUE (user_id, slug)
    )
    """,
    "CREATE INDEX benchmark_targets_user_idx ON benchmark_targets (user_id, enabled)",
    """
    CREATE TABLE benchmark_user_defaults (
        user_id        uuid        PRIMARY KEY REFERENCES users (id) ON DELETE RESTRICT,
        default_target text,
        mode           text        NOT NULL DEFAULT 'direct',
        engine         text        NOT NULL DEFAULT 'persistent_browser',
        provider       text        NOT NULL DEFAULT 'openai',
        model          text        NOT NULL DEFAULT 'gpt-4o-mini',
        config         jsonb       NOT NULL DEFAULT '{}'::jsonb,
        updated_at     timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_user_defaults_mode_valid CHECK (mode IN ('direct', 'mcp', 'browser')),
        CONSTRAINT benchmark_user_defaults_engine_valid CHECK (
            engine IN ('persistent_browser', 'rest')
        ),
        CONSTRAINT benchmark_user_defaults_provider_valid CHECK (
            provider IN ('openai', 'ollama', 'opencode', 'codex')
        )
    )
    """,
    f"""
    CREATE TABLE benchmark_runs (
        id                uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id           uuid        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        job_id            uuid        REFERENCES jobs (id) ON DELETE RESTRICT,
        target_id         uuid        NOT NULL REFERENCES benchmark_targets (id) ON DELETE RESTRICT,
        quiz_id           text        NOT NULL,
        mode              text        NOT NULL,
        engine            text        NOT NULL,
        provider          text        NOT NULL,
        model             text        NOT NULL,
        config            jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
        execution_status  text        NOT NULL DEFAULT 'pending',
        evaluation_status text        NOT NULL DEFAULT 'pending',
        progress          jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
        metrics           jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
        error_message     text,
        started_at        timestamptz,
        finished_at       timestamptz,
        graded_at         timestamptz,
        created_at        timestamptz NOT NULL DEFAULT now(),
        updated_at        timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_runs_mode_valid CHECK (mode IN ('direct', 'mcp', 'browser')),
        CONSTRAINT benchmark_runs_engine_valid CHECK (engine IN ('persistent_browser', 'rest')),
        CONSTRAINT benchmark_runs_exec_status CHECK (execution_status IN ({EXEC_STATUSES})),
        CONSTRAINT benchmark_runs_eval_status CHECK (evaluation_status IN ({EVAL_STATUSES}))
    )
    """,
    (
        "CREATE INDEX benchmark_runs_user_created_idx "
        "ON benchmark_runs (user_id, created_at DESC, id DESC)"
    ),
    "CREATE INDEX benchmark_runs_target_quiz_idx ON benchmark_runs (user_id, target_id, quiz_id)",
    "CREATE INDEX benchmark_runs_job_idx ON benchmark_runs (job_id) WHERE job_id IS NOT NULL",
    f"""
    CREATE TABLE benchmark_attempts (
        id                uuid             PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id            uuid             NOT NULL
            REFERENCES benchmark_runs (id) ON DELETE RESTRICT,
        attempt_number    integer          NOT NULL DEFAULT 1,
        moodle_attempt_id text,
        execution_status  text             NOT NULL DEFAULT 'pending',
        evaluation_status text             NOT NULL DEFAULT 'pending',
        raw_score         double precision,
        max_score         double precision,
        started_at        timestamptz,
        finished_at       timestamptz,
        graded_at         timestamptz,
        created_at        timestamptz      NOT NULL DEFAULT now(),
        updated_at        timestamptz      NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_attempts_num_pos CHECK (attempt_number >= 1),
        CONSTRAINT benchmark_attempts_exec_status CHECK (execution_status IN ({EXEC_STATUSES})),
        CONSTRAINT benchmark_attempts_eval_status CHECK (evaluation_status IN ({EVAL_STATUSES})),
        CONSTRAINT benchmark_attempts_run_num_key UNIQUE (run_id, attempt_number)
    )
    """,
    f"""
    CREATE TABLE benchmark_questions (
        id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id         uuid        NOT NULL REFERENCES benchmark_runs (id) ON DELETE RESTRICT,
        attempt_id     uuid        REFERENCES benchmark_attempts (id) ON DELETE RESTRICT,
        question_id    text        NOT NULL,
        question_key   text        NOT NULL,
        question_index integer     NOT NULL,
        question_type  text        NOT NULL,
        content        jsonb       NOT NULL DEFAULT '[]'::jsonb,
        options        jsonb       NOT NULL DEFAULT '[]'::jsonb,
        has_images     boolean     NOT NULL DEFAULT false,
        remaining_ms   integer,
        metadata       jsonb       NOT NULL DEFAULT '{{}}'::jsonb,
        created_at     timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_questions_idx_nonneg CHECK (question_index >= 0),
        CONSTRAINT benchmark_questions_type_valid CHECK (question_type IN ({QUESTION_TYPES})),
        CONSTRAINT benchmark_questions_run_qid_key UNIQUE (run_id, question_id)
    )
    """,
    (
        "CREATE INDEX benchmark_questions_run_order_idx "
        "ON benchmark_questions (run_id, question_index)"
    ),
    f"""
    CREATE TABLE benchmark_results (
        id                   uuid             PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id               uuid             NOT NULL
            REFERENCES benchmark_runs (id) ON DELETE RESTRICT,
        attempt_id           uuid             REFERENCES benchmark_attempts (id) ON DELETE RESTRICT,
        question_id          text             NOT NULL,
        question_key         text             NOT NULL,
        question_index       integer          NOT NULL,
        question_type        text             NOT NULL,
        is_visual            boolean          NOT NULL DEFAULT false,
        provider             text             NOT NULL,
        model                text             NOT NULL,
        raw_response         text,
        selected             jsonb            NOT NULL DEFAULT '[]'::jsonb,
        selected_option_keys jsonb            NOT NULL DEFAULT '[]'::jsonb,
        answer_text          text,
        answer_fields        jsonb            NOT NULL DEFAULT '{{}}'::jsonb,
        extraction_ms        double precision NOT NULL DEFAULT 0,
        download_ms          double precision NOT NULL DEFAULT 0,
        processing_ms        double precision NOT NULL DEFAULT 0,
        serialization_ms     double precision NOT NULL DEFAULT 0,
        prompt_build_ms      double precision NOT NULL DEFAULT 0,
        inference_ms         double precision NOT NULL DEFAULT 0,
        validation_ms        double precision NOT NULL DEFAULT 0,
        submission_ms        double precision NOT NULL DEFAULT 0,
        total_ms             double precision NOT NULL DEFAULT 0,
        status               text             NOT NULL,
        error_code           text,
        error_message        text,
        input_tokens         integer,
        output_tokens        integer,
        image_tokens         integer,
        estimated_cost_usd   double precision,
        cost_source          text,
        mcp_calls            integer          NOT NULL DEFAULT 0,
        image_count          integer          NOT NULL DEFAULT 0,
        image_bytes          bigint           NOT NULL DEFAULT 0,
        cache_hits           integer          NOT NULL DEFAULT 0,
        cache_misses         integer          NOT NULL DEFAULT 0,
        correct              boolean,
        score                double precision,
        max_score            double precision,
        correct_answer       jsonb,
        grading_source       text,
        grading_note         text,
        graded_at            timestamptz,
        created_at           timestamptz      NOT NULL DEFAULT now(),
        updated_at           timestamptz      NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_results_idx_nonneg CHECK (question_index >= 0),
        CONSTRAINT benchmark_results_type_valid CHECK (question_type IN ({QUESTION_TYPES})),
        CONSTRAINT benchmark_results_status_valid CHECK (status IN ({QUESTION_STATUSES})),
        CONSTRAINT benchmark_results_grading_source CHECK (
            grading_source IS NULL OR grading_source IN ('moodle', 'manual', 'key_import')
        ),
        CONSTRAINT benchmark_results_run_qid_key UNIQUE (run_id, question_id)
    )
    """,
    "CREATE INDEX benchmark_results_run_order_idx ON benchmark_results (run_id, question_index)",
    """
    CREATE TABLE benchmark_events (
        id         uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        run_id     uuid        NOT NULL REFERENCES benchmark_runs (id) ON DELETE RESTRICT,
        event_uid  text        NOT NULL,
        event_type text        NOT NULL,
        payload    jsonb       NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT benchmark_events_run_uid_key UNIQUE (run_id, event_uid)
    )
    """,
    "CREATE INDEX benchmark_events_run_created_idx ON benchmark_events (run_id, created_at, id)",
    "CREATE TRIGGER benchmark_events_no_update_delete BEFORE UPDATE OR DELETE ON benchmark_events "
    "FOR EACH ROW EXECUTE FUNCTION reject_row_mutation()",
    "CREATE TRIGGER benchmark_events_no_truncate BEFORE TRUNCATE ON benchmark_events "
    "FOR EACH STATEMENT EXECUTE FUNCTION reject_row_mutation()",
]

DOWNGRADE_SQL = [
    *(f"DROP TABLE {table}" for table in reversed(ALL_TABLES)),
    *_job_checks(caps=CAPS_V2, types=TYPES_V2),
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)
    app_role = context.get_x_argument(as_dictionary=True).get("app_role")
    if app_role:
        if not _IDENTIFIER.match(app_role):
            raise ValueError("invalid app_role identifier")
        all_list = ", ".join(ALL_TABLES)
        mutable_list = ", ".join(MUTABLE_TABLES)
        op.execute(f'REVOKE ALL ON {all_list} FROM "{app_role}"')
        op.execute(f'GRANT SELECT, INSERT, UPDATE ON {mutable_list} TO "{app_role}"')
        op.execute(f'GRANT SELECT, INSERT ON benchmark_events TO "{app_role}"')


def downgrade() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_destructive") != "true":
        raise RuntimeError(
            "downgrade of 0004 drops benchmark tables; pass -x allow_destructive=true "
            "only against a disposable database"
        )
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
