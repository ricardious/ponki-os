"""Stop an API deploy when the production database lacks migrations this code needs (ADR-0032).

The runner has no database access on purpose, so the owner records the applied revision in the
repository variable ``PONKI_SCHEMA_REVISION`` (not a secret) right after migrating. A missing or
different value blocks the deploy: an API ahead of its database fails on real requests.

Usage::

    PONKI_SCHEMA_REVISION=0007 python infrastructure/scripts/check_schema_revision.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic.script import ScriptDirectory

MIGRATIONS = Path(__file__).resolve().parents[2] / "apps/api/migrations"
VARIABLE = "PONKI_SCHEMA_REVISION"


def problem(recorded: str, migrations: Path = MIGRATIONS) -> str | None:
    """Why the deploy must stop, or ``None``."""
    script = ScriptDirectory(str(migrations))
    heads = script.get_heads()
    if len(heads) != 1:
        return f"expected one migration head, found {len(heads)}: {', '.join(heads)}"
    head = heads[0]
    recorded = recorded.strip()
    if recorded == head:
        return None
    known = [revision.revision for revision in script.walk_revisions()]  # newest first
    if not recorded:
        pending = "unknown: the variable is not set"
    elif recorded in known:
        pending = ", ".join(reversed(known[: known.index(recorded)]))
    else:
        pending = f"unknown: {recorded!r} is not a revision of this code"
    return (
        f"the database is not confirmed at revision {head} (pending: {pending}). "
        f"Migrate it first, then run: gh variable set {VARIABLE} --body {head}"
    )


def main() -> int:
    if reason := problem(os.environ.get(VARIABLE, "")):
        print(f"::error::{reason}", file=sys.stderr)
        return 1
    print("The recorded database revision matches this code.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
