"""Phase 2: agent job types, approval states, artifacts and approvals (ADR-0010).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01

Apply BEFORE deploying an API with contracts >= 0.2.0: that API writes ``artifacts`` when a job
completes. An API on contracts 0.1.x keeps working on this schema.

``artifacts`` and ``approvals`` are insert-only. The trigger enforces it for every role because
the cluster's default privileges may grant the application role UPDATE/DELETE on new tables.
"""

import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

TABLES = ("artifacts", "approvals")

CAPS_V1 = "'[\"echo\"]'::jsonb"
CAPS_V2 = '\'["echo", "agent_codex", "agent_opencode"]\'::jsonb'
EVENTS_V1 = (
    "'created', 'claimed', 'completed', 'failed', 'retry_scheduled', "
    "'lease_expired', 'deadline_exceeded', 'cancelled'"
)


def _replace_check(table: str, name: str, expression: str) -> list[str]:
    return [
        f"ALTER TABLE {table} DROP CONSTRAINT {name}",
        f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})",
    ]


def _checks(*, caps: str, types: str, statuses: str, open_statuses: str, events: str) -> list[str]:
    return [
        *_replace_check(
            "workers",
            "workers_capabilities_valid",
            "jsonb_typeof(capabilities) = 'array' AND jsonb_array_length(capabilities) >= 1 "
            f"AND capabilities <@ {caps}",
        ),
        *_replace_check("jobs", "jobs_type_valid", f"type IN ({types})"),
        *_replace_check("jobs", "jobs_status_valid", f"status IN ({statuses})"),
        *_replace_check(
            "jobs",
            "jobs_required_capabilities_valid",
            f"jsonb_typeof(required_capabilities) = 'array' AND required_capabilities <@ {caps}",
        ),
        *_replace_check(
            "jobs",
            "jobs_completed_at_coherent",
            f"(status IN ({open_statuses})) = (completed_at IS NULL)",
        ),
        *_replace_check("job_events", "job_events_type_valid", f"event_type IN ({events})"),
    ]


UPGRADE_SQL = [
    *_checks(
        caps=CAPS_V2,
        types="'echo', 'agent_codex', 'agent_opencode'",
        statuses="'QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'COMPLETED', 'REJECTED', 'FAILED', "
        "'CANCELLED'",
        open_statuses="'QUEUED', 'RUNNING', 'WAITING_APPROVAL'",
        events=f"{EVENTS_V1}, 'approval_requested', 'approved', 'rejected'",
    ),
    """
    ALTER TABLE jobs ADD CONSTRAINT jobs_approval_has_result CHECK (
        status NOT IN ('WAITING_APPROVAL', 'REJECTED') OR result IS NOT NULL
    )
    """,
    """
    CREATE TABLE artifacts (
        id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        job_id      uuid        NOT NULL REFERENCES jobs (id) ON DELETE RESTRICT,
        name        text        NOT NULL,
        media_type  text        NOT NULL,
        size_bytes  bigint      NOT NULL,
        sha256      text        NOT NULL,
        created_at  timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT artifacts_name_len CHECK (char_length(name) BETWEEN 1 AND 200),
        CONSTRAINT artifacts_name_relative CHECK (
            name !~ '(^/|\\\\|(^|/)\\.\\.?(/|$)|//|/$)'
        ),
        CONSTRAINT artifacts_media_type_len CHECK (char_length(media_type) BETWEEN 3 AND 100),
        CONSTRAINT artifacts_size_range CHECK (size_bytes BETWEEN 0 AND 104857600),
        CONSTRAINT artifacts_sha256_format CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT artifacts_job_name_key UNIQUE (job_id, name)
    )
    """,
    """
    CREATE TABLE approvals (
        id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        job_id          uuid        NOT NULL REFERENCES jobs (id) ON DELETE RESTRICT,
        subject_sha256  text        NOT NULL,
        decision        text        NOT NULL,
        decided_by      uuid        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        note            text,
        created_at      timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT approvals_subject_format CHECK (subject_sha256 ~ '^[0-9a-f]{64}$'),
        CONSTRAINT approvals_decision_valid CHECK (decision IN ('approved', 'rejected')),
        CONSTRAINT approvals_note_len CHECK (note IS NULL OR char_length(note) <= 500),
        CONSTRAINT approvals_job_key UNIQUE (job_id)
    )
    """,
    "CREATE INDEX approvals_decided_by_idx ON approvals (decided_by)",
    """
    CREATE FUNCTION reject_row_mutation() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION '% is append-only (% rejected)', TG_TABLE_NAME, TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$
    """,
    *(
        statement
        for table in TABLES
        for statement in (
            f"CREATE TRIGGER {table}_no_update_delete BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reject_row_mutation()",
            f"CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION reject_row_mutation()",
        )
    ),
]

DOWNGRADE_SQL = [
    *(f"DROP TABLE {table}" for table in reversed(TABLES)),
    "DROP FUNCTION reject_row_mutation()",
    "ALTER TABLE jobs DROP CONSTRAINT jobs_approval_has_result",
    # Fails (and rolls back) if rows already use phase 2 values: nothing is rewritten silently.
    *_checks(
        caps=CAPS_V1,
        types="'echo'",
        statuses="'QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED'",
        open_statuses="'QUEUED', 'RUNNING'",
        events=EVENTS_V1,
    ),
]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)
    app_role = context.get_x_argument(as_dictionary=True).get("app_role")
    if app_role:
        if not _IDENTIFIER.match(app_role):
            raise ValueError("invalid app_role identifier")
        op.execute(f'REVOKE ALL ON artifacts, approvals FROM "{app_role}"')
        op.execute(f'GRANT SELECT, INSERT ON artifacts, approvals TO "{app_role}"')


def downgrade() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_destructive") != "true":
        raise RuntimeError(
            "downgrade of 0002 drops artifacts and approvals; pass -x allow_destructive=true "
            "only against a disposable database"
        )
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
