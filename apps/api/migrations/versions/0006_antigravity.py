"""Allow Antigravity jobs and worker capabilities."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _checks(*, enabled: bool) -> None:
    caps = '"echo", "agent_codex", "agent_opencode", "quiz_moodle"'
    types = "'echo', 'agent_codex', 'agent_opencode', 'quiz.moodle', 'quiz.moodle.sync_grades'"
    if enabled:
        caps += ', "agent_antigravity"'
        types += ", 'agent_antigravity'"
    for table, column, minimum in (
        ("workers", "capabilities", " AND jsonb_array_length(capabilities) >= 1"),
        ("jobs", "required_capabilities", ""),
    ):
        name = f"{table}_{column}_valid"
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(
            name,
            table,
            f"jsonb_typeof({column}) = 'array'{minimum} AND {column} <@ '[{caps}]'::jsonb",
        )
    op.drop_constraint("jobs_type_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_type_valid", "jobs", f"type IN ({types})")


def upgrade() -> None:
    _checks(enabled=True)


def downgrade() -> None:
    # PostgreSQL rejects rollback if existing data requires the new capability.
    _checks(enabled=False)
