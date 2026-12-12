"""Rename Moodle benchmark tables, constraints, indexes, triggers and job types to quiz_*.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-12

Non-destructive rename of the ADR-0027 schema from ``benchmark_*`` to ``quiz_*`` and
``benchmark.moodle*`` / ``benchmark_moodle`` to ``quiz.moodle*`` / ``quiz_moodle``.
"""

import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

CAPS_V4 = '\'["echo", "agent_codex", "agent_opencode", "benchmark_moodle"]\'::jsonb'
CAPS_V5 = '\'["echo", "agent_codex", "agent_opencode", "quiz_moodle"]\'::jsonb'

TYPES_V4 = (
    "'echo', 'agent_codex', 'agent_opencode', 'benchmark.moodle', 'benchmark.moodle.sync_grades'"
)
TYPES_V5 = "'echo', 'agent_codex', 'agent_opencode', 'quiz.moodle', 'quiz.moodle.sync_grades'"

TABLE_RENAMES: tuple[tuple[str, str], ...] = (
    ("benchmark_targets", "quiz_targets"),
    ("benchmark_user_defaults", "quiz_user_defaults"),
    ("benchmark_runs", "quiz_runs"),
    ("benchmark_attempts", "quiz_attempts"),
    ("benchmark_questions", "quiz_questions"),
    ("benchmark_results", "quiz_results"),
    ("benchmark_events", "quiz_events"),
)

# (new_table, old_constraint, new_constraint)
CONSTRAINT_RENAMES: tuple[tuple[str, str, str], ...] = (
    ("quiz_targets", "benchmark_targets_pkey", "quiz_targets_pkey"),
    ("quiz_targets", "benchmark_targets_user_id_fkey", "quiz_targets_user_id_fkey"),
    ("quiz_targets", "benchmark_targets_worker_id_fkey", "quiz_targets_worker_id_fkey"),
    ("quiz_targets", "benchmark_targets_slug_format", "quiz_targets_slug_format"),
    ("quiz_targets", "benchmark_targets_label_len", "quiz_targets_label_len"),
    ("quiz_targets", "benchmark_targets_url_len", "quiz_targets_url_len"),
    ("quiz_targets", "benchmark_targets_hosts_array", "quiz_targets_hosts_array"),
    ("quiz_targets", "benchmark_targets_auth_mode", "quiz_targets_auth_mode"),
    ("quiz_targets", "benchmark_targets_conn_status", "quiz_targets_conn_status"),
    ("quiz_targets", "benchmark_targets_user_slug_key", "quiz_targets_user_slug_key"),
    ("quiz_user_defaults", "benchmark_user_defaults_pkey", "quiz_user_defaults_pkey"),
    (
        "quiz_user_defaults",
        "benchmark_user_defaults_user_id_fkey",
        "quiz_user_defaults_user_id_fkey",
    ),
    ("quiz_user_defaults", "benchmark_user_defaults_mode_valid", "quiz_user_defaults_mode_valid"),
    (
        "quiz_user_defaults",
        "benchmark_user_defaults_engine_valid",
        "quiz_user_defaults_engine_valid",
    ),
    (
        "quiz_user_defaults",
        "benchmark_user_defaults_provider_valid",
        "quiz_user_defaults_provider_valid",
    ),
    ("quiz_runs", "benchmark_runs_pkey", "quiz_runs_pkey"),
    ("quiz_runs", "benchmark_runs_user_id_fkey", "quiz_runs_user_id_fkey"),
    ("quiz_runs", "benchmark_runs_job_id_fkey", "quiz_runs_job_id_fkey"),
    ("quiz_runs", "benchmark_runs_target_id_fkey", "quiz_runs_target_id_fkey"),
    ("quiz_runs", "benchmark_runs_mode_valid", "quiz_runs_mode_valid"),
    ("quiz_runs", "benchmark_runs_engine_valid", "quiz_runs_engine_valid"),
    ("quiz_runs", "benchmark_runs_exec_status", "quiz_runs_exec_status"),
    ("quiz_runs", "benchmark_runs_eval_status", "quiz_runs_eval_status"),
    ("quiz_attempts", "benchmark_attempts_pkey", "quiz_attempts_pkey"),
    ("quiz_attempts", "benchmark_attempts_run_id_fkey", "quiz_attempts_run_id_fkey"),
    ("quiz_attempts", "benchmark_attempts_num_pos", "quiz_attempts_num_pos"),
    ("quiz_attempts", "benchmark_attempts_exec_status", "quiz_attempts_exec_status"),
    ("quiz_attempts", "benchmark_attempts_eval_status", "quiz_attempts_eval_status"),
    ("quiz_attempts", "benchmark_attempts_run_num_key", "quiz_attempts_run_num_key"),
    ("quiz_questions", "benchmark_questions_pkey", "quiz_questions_pkey"),
    ("quiz_questions", "benchmark_questions_run_id_fkey", "quiz_questions_run_id_fkey"),
    ("quiz_questions", "benchmark_questions_attempt_id_fkey", "quiz_questions_attempt_id_fkey"),
    ("quiz_questions", "benchmark_questions_idx_nonneg", "quiz_questions_idx_nonneg"),
    ("quiz_questions", "benchmark_questions_type_valid", "quiz_questions_type_valid"),
    ("quiz_questions", "benchmark_questions_run_qid_key", "quiz_questions_run_qid_key"),
    ("quiz_results", "benchmark_results_pkey", "quiz_results_pkey"),
    ("quiz_results", "benchmark_results_run_id_fkey", "quiz_results_run_id_fkey"),
    ("quiz_results", "benchmark_results_attempt_id_fkey", "quiz_results_attempt_id_fkey"),
    ("quiz_results", "benchmark_results_idx_nonneg", "quiz_results_idx_nonneg"),
    ("quiz_results", "benchmark_results_type_valid", "quiz_results_type_valid"),
    ("quiz_results", "benchmark_results_status_valid", "quiz_results_status_valid"),
    ("quiz_results", "benchmark_results_grading_source", "quiz_results_grading_source"),
    ("quiz_results", "benchmark_results_run_qid_key", "quiz_results_run_qid_key"),
    ("quiz_events", "benchmark_events_pkey", "quiz_events_pkey"),
    ("quiz_events", "benchmark_events_run_id_fkey", "quiz_events_run_id_fkey"),
    ("quiz_events", "benchmark_events_run_uid_key", "quiz_events_run_uid_key"),
)

INDEX_RENAMES: tuple[tuple[str, str], ...] = (
    ("benchmark_targets_user_idx", "quiz_targets_user_idx"),
    ("benchmark_runs_user_created_idx", "quiz_runs_user_created_idx"),
    ("benchmark_runs_target_quiz_idx", "quiz_runs_target_quiz_idx"),
    ("benchmark_runs_job_idx", "quiz_runs_job_idx"),
    ("benchmark_questions_run_order_idx", "quiz_questions_run_order_idx"),
    ("benchmark_results_run_order_idx", "quiz_results_run_order_idx"),
    ("benchmark_events_run_created_idx", "quiz_events_run_created_idx"),
)

TRIGGER_RENAMES: tuple[tuple[str, str, str], ...] = (
    ("quiz_events", "benchmark_events_no_update_delete", "quiz_events_no_update_delete"),
    ("quiz_events", "benchmark_events_no_truncate", "quiz_events_no_truncate"),
)

MUTABLE_QUIZ_TABLES = (
    "quiz_targets",
    "quiz_user_defaults",
    "quiz_runs",
    "quiz_attempts",
    "quiz_questions",
    "quiz_results",
)
ALL_QUIZ_TABLES = (*MUTABLE_QUIZ_TABLES, "quiz_events")


def _drop_job_checks() -> list[str]:
    return [
        "ALTER TABLE workers DROP CONSTRAINT workers_capabilities_valid",
        "ALTER TABLE jobs DROP CONSTRAINT jobs_type_valid",
        "ALTER TABLE jobs DROP CONSTRAINT jobs_required_capabilities_valid",
    ]


def _add_job_checks(*, caps: str, types: str) -> list[str]:
    return [
        "ALTER TABLE workers ADD CONSTRAINT workers_capabilities_valid CHECK ("
        "jsonb_typeof(capabilities) = 'array' AND jsonb_array_length(capabilities) >= 1 "
        f"AND capabilities <@ {caps})",
        f"ALTER TABLE jobs ADD CONSTRAINT jobs_type_valid CHECK (type IN ({types}))",
        "ALTER TABLE jobs ADD CONSTRAINT jobs_required_capabilities_valid CHECK ("
        f"jsonb_typeof(required_capabilities) = 'array' AND required_capabilities <@ {caps})",
    ]


UPGRADE_DATA_SQL: tuple[str, ...] = (
    """
    UPDATE workers
    SET capabilities = (
        SELECT jsonb_agg(
            CASE WHEN elem = 'benchmark_moodle' THEN to_jsonb('quiz_moodle'::text)
                 ELSE to_jsonb(elem) END
        )
        FROM jsonb_array_elements_text(capabilities) AS elem
    )
    WHERE capabilities ? 'benchmark_moodle'
    """,
    "UPDATE jobs SET type = 'quiz.moodle' WHERE type = 'benchmark.moodle'",
    "UPDATE jobs SET type = 'quiz.moodle.sync_grades' WHERE type = 'benchmark.moodle.sync_grades'",
    """
    UPDATE jobs
    SET required_capabilities = (
        SELECT jsonb_agg(
            CASE WHEN elem = 'benchmark_moodle' THEN to_jsonb('quiz_moodle'::text)
                 ELSE to_jsonb(elem) END
        )
        FROM jsonb_array_elements_text(required_capabilities) AS elem
    )
    WHERE required_capabilities ? 'benchmark_moodle'
    """,
    """
    UPDATE jobs
    SET payload = (payload - 'benchmark_run_id')
        || jsonb_build_object('quiz_run_id', payload->'benchmark_run_id')
    WHERE type IN ('quiz.moodle', 'quiz.moodle.sync_grades')
      AND payload ? 'benchmark_run_id'
    """,
    """
    UPDATE jobs
    SET result = (result - 'benchmark_run_id')
        || jsonb_build_object('quiz_run_id', result->'benchmark_run_id')
    WHERE type IN ('quiz.moodle', 'quiz.moodle.sync_grades')
      AND result IS NOT NULL
      AND result ? 'benchmark_run_id'
    """,
)

DOWNGRADE_DATA_SQL: tuple[str, ...] = (
    """
    UPDATE workers
    SET capabilities = (
        SELECT jsonb_agg(
            CASE WHEN elem = 'quiz_moodle' THEN to_jsonb('benchmark_moodle'::text)
                 ELSE to_jsonb(elem) END
        )
        FROM jsonb_array_elements_text(capabilities) AS elem
    )
    WHERE capabilities ? 'quiz_moodle'
    """,
    "UPDATE jobs SET type = 'benchmark.moodle' WHERE type = 'quiz.moodle'",
    "UPDATE jobs SET type = 'benchmark.moodle.sync_grades' WHERE type = 'quiz.moodle.sync_grades'",
    """
    UPDATE jobs
    SET required_capabilities = (
        SELECT jsonb_agg(
            CASE WHEN elem = 'quiz_moodle' THEN to_jsonb('benchmark_moodle'::text)
                 ELSE to_jsonb(elem) END
        )
        FROM jsonb_array_elements_text(required_capabilities) AS elem
    )
    WHERE required_capabilities ? 'quiz_moodle'
    """,
    """
    UPDATE jobs
    SET payload = (payload - 'quiz_run_id')
        || jsonb_build_object('benchmark_run_id', payload->'quiz_run_id')
    WHERE type IN ('benchmark.moodle', 'benchmark.moodle.sync_grades')
      AND payload ? 'quiz_run_id'
    """,
    """
    UPDATE jobs
    SET result = (result - 'quiz_run_id')
        || jsonb_build_object('benchmark_run_id', result->'quiz_run_id')
    WHERE type IN ('benchmark.moodle', 'benchmark.moodle.sync_grades')
      AND result IS NOT NULL
      AND result ? 'quiz_run_id'
    """,
)


def upgrade() -> None:
    for stmt in _drop_job_checks():
        op.execute(stmt)
    for stmt in UPGRADE_DATA_SQL:
        op.execute(stmt)
    for stmt in _add_job_checks(caps=CAPS_V5, types=TYPES_V5):
        op.execute(stmt)

    for old_table, new_table in TABLE_RENAMES:
        op.execute(f"ALTER TABLE {old_table} RENAME TO {new_table}")
    for table, old_c, new_c in CONSTRAINT_RENAMES:
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {old_c} TO {new_c}")
    for old_idx, new_idx in INDEX_RENAMES:
        op.execute(f"ALTER INDEX {old_idx} RENAME TO {new_idx}")
    for table, old_trg, new_trg in TRIGGER_RENAMES:
        op.execute(f"ALTER TRIGGER {old_trg} ON {table} RENAME TO {new_trg}")

    app_role = context.get_x_argument(as_dictionary=True).get("app_role")
    if app_role:
        if not _IDENTIFIER.match(app_role):
            raise ValueError("invalid app_role identifier")
        all_list = ", ".join(ALL_QUIZ_TABLES)
        mutable_list = ", ".join(MUTABLE_QUIZ_TABLES)
        op.execute(f'REVOKE ALL ON {all_list} FROM "{app_role}"')
        op.execute(f'GRANT SELECT, INSERT, UPDATE ON {mutable_list} TO "{app_role}"')
        op.execute(f'GRANT SELECT, INSERT ON quiz_events TO "{app_role}"')


def downgrade() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_destructive") != "true":
        raise RuntimeError(
            "downgrade of 0005 renames quiz tables back to benchmark_*; pass "
            "-x allow_destructive=true only against a disposable database"
        )
    for table, old_trg, new_trg in reversed(TRIGGER_RENAMES):
        op.execute(f"ALTER TRIGGER {new_trg} ON {table} RENAME TO {old_trg}")
    for old_idx, new_idx in reversed(INDEX_RENAMES):
        op.execute(f"ALTER INDEX {new_idx} RENAME TO {old_idx}")
    for table, old_c, new_c in reversed(CONSTRAINT_RENAMES):
        op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {new_c} TO {old_c}")
    for old_table, new_table in reversed(TABLE_RENAMES):
        op.execute(f"ALTER TABLE {new_table} RENAME TO {old_table}")

    for stmt in _drop_job_checks():
        op.execute(stmt)
    for stmt in DOWNGRADE_DATA_SQL:
        op.execute(stmt)
    for stmt in _add_job_checks(caps=CAPS_V4, types=TYPES_V4):
        op.execute(stmt)
