"""Remove privileges the application role never needed (DATABASE.md, least privilege).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02

``app-grants.sql`` used to grant DELETE on every table, and write access to ``users`` and
``alembic_version``, through default privileges that outlived the narrower grants of 0001.
This revision resets every table to the exact list below and drops those defaults. No data or
schema change. Without ``-x app_role=...`` it only records the revision.
"""

import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def upgrade() -> None:
    role = context.get_x_argument(as_dictionary=True).get("app_role")
    if not role:
        return
    if not _IDENTIFIER.match(role):
        raise ValueError("invalid app_role identifier")
    for statement in (
        "REVOKE ALL ON ALL TABLES IN SCHEMA %1$I FROM %2$I",
        # Defaults belong to the role that creates the tables: the one running migrations.
        "ALTER DEFAULT PRIVILEGES IN SCHEMA %1$I REVOKE ALL ON TABLES FROM %2$I",
    ):
        op.execute(f"DO $$ BEGIN EXECUTE format('{statement}', current_schema(), '{role}'); END $$")
    op.execute(f'GRANT SELECT ON users TO "{role}"')
    op.execute(f'GRANT SELECT, INSERT, UPDATE ON workers, worker_tokens, jobs TO "{role}"')
    op.execute(f'GRANT SELECT, INSERT ON job_events, artifacts, approvals TO "{role}"')


def downgrade() -> None:
    """Nothing to restore: 0002 works with these privileges."""
