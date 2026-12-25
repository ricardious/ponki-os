"""Dashboard login codes and revocable sessions (ADR-0029). Additive only.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-24
"""

import re

from alembic import context, op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE dashboard_sessions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id uuid NOT NULL REFERENCES users (id),
            code_hash text NOT NULL UNIQUE CHECK (code_hash ~ '^[0-9a-f]{64}$'),
            code_expires_at timestamptz NOT NULL,
            token_hash text UNIQUE CHECK (token_hash ~ '^[0-9a-f]{64}$'),
            redeemed_at timestamptz,
            expires_at timestamptz,
            revoked_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT dashboard_sessions_redeemed_coherent CHECK (
                (redeemed_at IS NULL) = (token_hash IS NULL)
                AND (redeemed_at IS NULL) = (expires_at IS NULL)
            )
        )
        """
    )
    op.execute(
        "CREATE INDEX dashboard_sessions_active_idx ON dashboard_sessions (user_id) "
        "WHERE revoked_at IS NULL"
    )
    role = context.get_x_argument(as_dictionary=True).get("app_role")
    if role:
        if not _IDENTIFIER.match(role):
            raise ValueError("invalid app_role identifier")
        op.execute(f'REVOKE ALL ON dashboard_sessions FROM "{role}"')
        op.execute(f'GRANT SELECT, INSERT, UPDATE ON dashboard_sessions TO "{role}"')


def downgrade() -> None:
    if context.get_x_argument(as_dictionary=True).get("allow_destructive") != "true":
        raise RuntimeError("downgrade of 0007 closes every session; pass -x allow_destructive=true")
    op.execute("DROP TABLE dashboard_sessions")
