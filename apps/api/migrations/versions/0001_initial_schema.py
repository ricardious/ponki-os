"""Initial Phase 1 schema: users, workers, worker_tokens, jobs, job_events.

Revision ID: 0001
Revises:
Create Date: 2026-12-01

Design notes (see docs/DATABASE.md, ADR-0005, ADR-0006 and migrations/README.md):

* UUIDs from ``gen_random_uuid()`` (core PostgreSQL >= 13, no extension needed).
* ``jobs (assigned_worker_id, user_id) -> workers (id, user_id)`` makes it impossible to
  assign a job to a worker of another user, independently of application code.
* ``jobs_lease_coherent``: RUNNING <=> worker + lease token + lease expiry are all set.
  Outside RUNNING no lease survives; ``assigned_worker_id`` may remain for traceability.
* ``job_events`` is append-only: UPDATE/DELETE/TRUNCATE are rejected by triggers and the
  application role only receives SELECT/INSERT on it.
* Capability/type/status allowlists are CHECKs; extending them is a new, reviewed revision.
"""

import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

TABLES = ("users", "workers", "worker_tokens", "jobs", "job_events")

UPGRADE_SQL = [
    # ------------------------------------------------------------------ users
    """
    CREATE TABLE users (
        id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        name        text        NOT NULL,
        email       text        NOT NULL,
        role        text        NOT NULL DEFAULT 'admin',
        created_at  timestamptz NOT NULL DEFAULT now(),
        updated_at  timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT users_name_len CHECK (char_length(name) BETWEEN 1 AND 200),
        CONSTRAINT users_email_normalized CHECK (
            email = lower(btrim(email)) AND char_length(email) BETWEEN 3 AND 320
            AND position('@' IN email) > 1
        ),
        CONSTRAINT users_role_valid CHECK (role IN ('admin')),
        CONSTRAINT users_email_key UNIQUE (email)
    )
    """,
    # ---------------------------------------------------------------- workers
    """
    CREATE TABLE workers (
        id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id         uuid        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        name            text        NOT NULL,
        capabilities    jsonb       NOT NULL DEFAULT '[]'::jsonb,
        enabled         boolean     NOT NULL DEFAULT true,
        last_heartbeat  timestamptz,
        created_at      timestamptz NOT NULL DEFAULT now(),
        updated_at      timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT workers_name_len CHECK (char_length(name) BETWEEN 1 AND 64),
        CONSTRAINT workers_capabilities_valid CHECK (
            jsonb_typeof(capabilities) = 'array'
            AND jsonb_array_length(capabilities) >= 1
            AND capabilities <@ '["echo"]'::jsonb
        ),
        -- Target of the composite FK from jobs (same-user ownership).
        CONSTRAINT workers_id_user_key UNIQUE (id, user_id)
    )
    """,
    "CREATE INDEX workers_user_created_idx ON workers (user_id, created_at, id)",
    # ---------------------------------------------------------- worker_tokens
    """
    CREATE TABLE worker_tokens (
        id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        worker_id   uuid        NOT NULL REFERENCES workers (id) ON DELETE RESTRICT,
        token_hash  text        NOT NULL,
        expires_at  timestamptz NOT NULL,
        revoked_at  timestamptz,
        created_at  timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT worker_tokens_hash_format CHECK (token_hash ~ '^[0-9a-f]{64}$'),
        CONSTRAINT worker_tokens_expiry_after_creation CHECK (expires_at > created_at),
        CONSTRAINT worker_tokens_token_hash_key UNIQUE (token_hash)
    )
    """,
    "CREATE INDEX worker_tokens_worker_idx ON worker_tokens (worker_id)",
    # ------------------------------------------------------------------- jobs
    """
    CREATE TABLE jobs (
        id                     uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id                uuid        NOT NULL REFERENCES users (id) ON DELETE RESTRICT,
        type                   text        NOT NULL,
        status                 text        NOT NULL DEFAULT 'QUEUED',
        priority               integer     NOT NULL,
        payload                jsonb       NOT NULL,
        result                 jsonb,
        required_capabilities  jsonb       NOT NULL DEFAULT '[]'::jsonb,
        assigned_worker_id     uuid,
        attempts               integer     NOT NULL DEFAULT 0,
        max_attempts           integer     NOT NULL,
        idempotency_key        text,
        lease_token            uuid,
        lease_expires_at       timestamptz,
        scheduled_at           timestamptz NOT NULL DEFAULT now(),
        deadline_at            timestamptz,
        error                  jsonb,
        created_at             timestamptz NOT NULL DEFAULT now(),
        updated_at             timestamptz NOT NULL DEFAULT now(),
        completed_at           timestamptz,
        CONSTRAINT jobs_type_valid CHECK (type IN ('echo')),
        CONSTRAINT jobs_status_valid CHECK (
            status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED')
        ),
        CONSTRAINT jobs_priority_range CHECK (priority BETWEEN 0 AND 100),
        CONSTRAINT jobs_payload_object CHECK (jsonb_typeof(payload) = 'object'),
        CONSTRAINT jobs_result_object CHECK (result IS NULL OR jsonb_typeof(result) = 'object'),
        CONSTRAINT jobs_error_object CHECK (error IS NULL OR jsonb_typeof(error) = 'object'),
        CONSTRAINT jobs_required_capabilities_valid CHECK (
            jsonb_typeof(required_capabilities) = 'array'
            AND required_capabilities <@ '["echo"]'::jsonb
        ),
        CONSTRAINT jobs_attempts_range CHECK (
            attempts >= 0 AND max_attempts BETWEEN 1 AND 10 AND attempts <= max_attempts
        ),
        CONSTRAINT jobs_idempotency_key_format CHECK (
            idempotency_key IS NULL OR idempotency_key ~ '^[A-Za-z0-9._:-]{1,128}$'
        ),
        CONSTRAINT jobs_lease_coherent CHECK (
            (status = 'RUNNING' AND assigned_worker_id IS NOT NULL
                AND lease_token IS NOT NULL AND lease_expires_at IS NOT NULL)
            OR (status <> 'RUNNING' AND lease_token IS NULL AND lease_expires_at IS NULL)
        ),
        CONSTRAINT jobs_completed_at_coherent CHECK (
            (status IN ('QUEUED', 'RUNNING')) = (completed_at IS NULL)
        ),
        CONSTRAINT jobs_completed_has_result CHECK (status <> 'COMPLETED' OR result IS NOT NULL),
        CONSTRAINT jobs_user_idempotency_key UNIQUE (user_id, idempotency_key),
        CONSTRAINT jobs_assigned_worker_same_user_fkey
            FOREIGN KEY (assigned_worker_id, user_id)
            REFERENCES workers (id, user_id) ON DELETE RESTRICT
    )
    """,
    # Acquisition: equality on user_id + ORDER BY of the claim query, only QUEUED rows.
    """
    CREATE INDEX jobs_claim_idx ON jobs (user_id, priority DESC, scheduled_at, created_at, id)
        WHERE status = 'QUEUED'
    """,
    "CREATE INDEX jobs_lease_expiry_idx ON jobs (lease_expires_at) WHERE status = 'RUNNING'",
    """
    CREATE INDEX jobs_deadline_idx ON jobs (deadline_at)
        WHERE status IN ('QUEUED', 'RUNNING') AND deadline_at IS NOT NULL
    """,
    # Admin listings (keyset on created_at DESC, id DESC), with and without status filter.
    "CREATE INDEX jobs_user_created_idx ON jobs (user_id, created_at DESC, id DESC)",
    "CREATE INDEX jobs_user_status_created_idx ON jobs (user_id, status, created_at DESC, id DESC)",
    # Supports the composite FK (worker deletes/updates) and per-worker lookups.
    """
    CREATE INDEX jobs_assigned_worker_idx ON jobs (assigned_worker_id, user_id)
        WHERE assigned_worker_id IS NOT NULL
    """,
    # ------------------------------------------------------------- job_events
    """
    CREATE TABLE job_events (
        id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
        job_id      uuid        NOT NULL REFERENCES jobs (id) ON DELETE RESTRICT,
        worker_id   uuid        REFERENCES workers (id) ON DELETE RESTRICT,
        event_type  text        NOT NULL,
        metadata    jsonb       NOT NULL DEFAULT '{}'::jsonb,
        -- clock_timestamp(): several events of one transaction keep their real order.
        created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
        CONSTRAINT job_events_type_valid CHECK (event_type IN (
            'created', 'claimed', 'completed', 'failed', 'retry_scheduled',
            'lease_expired', 'deadline_exceeded', 'cancelled'
        )),
        CONSTRAINT job_events_metadata_object CHECK (jsonb_typeof(metadata) = 'object')
    )
    """,
    "CREATE INDEX job_events_job_created_idx ON job_events (job_id, created_at, id)",
    "CREATE INDEX job_events_worker_idx ON job_events (worker_id) WHERE worker_id IS NOT NULL",
    # Append-only guard. Retention/purge must be an explicit, reviewed maintenance revision run
    # by the migrator (which may disable the trigger inside that transaction).
    """
    CREATE FUNCTION job_events_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'job_events is append-only (% rejected)', TG_OP
            USING ERRCODE = 'insufficient_privilege';
    END;
    $$
    """,
    """
    CREATE TRIGGER job_events_no_update_delete
        BEFORE UPDATE OR DELETE ON job_events
        FOR EACH ROW EXECUTE FUNCTION job_events_append_only()
    """,
    """
    CREATE TRIGGER job_events_no_truncate
        BEFORE TRUNCATE ON job_events
        FOR EACH STATEMENT EXECUTE FUNCTION job_events_append_only()
    """,
]


def _grant_sql(role: str) -> list[str]:
    """Least privilege for the application role: DML only, no DELETE, events insert-only."""
    if not _IDENTIFIER.match(role):
        raise ValueError("invalid app_role identifier")
    q = f'"{role}"'
    return [
        # The role was validated as a plain identifier above, so it is safe as a literal.
        f"DO $$ BEGIN EXECUTE format('GRANT USAGE ON SCHEMA %I TO %I', current_schema(), "
        f"'{role}'); END $$",
        f"GRANT SELECT ON users TO {q}",
        f"GRANT SELECT, INSERT, UPDATE ON workers, worker_tokens, jobs TO {q}",
        f"GRANT SELECT, INSERT ON job_events TO {q}",
    ]


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)
    app_role = context.get_x_argument(as_dictionary=True).get("app_role")
    if app_role:
        for statement in _grant_sql(app_role):
            op.execute(statement)


def downgrade() -> None:
    allow = context.get_x_argument(as_dictionary=True).get("allow_destructive")
    if allow != "true":
        raise RuntimeError(
            "downgrade of 0001 drops every PonkiOS table; pass -x allow_destructive=true "
            "only against a disposable database"
        )
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION job_events_append_only()")
