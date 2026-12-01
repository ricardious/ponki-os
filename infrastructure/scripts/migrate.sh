#!/usr/bin/env bash
# Run Alembic migrations from conventional CPython (never from a Worker or on request).
#
#   export PONKI_MIGRATIONS_DATABASE_URL='postgresql://ponki_migrator:...@host/db?sslmode=require'
#   infrastructure/scripts/migrate.sh                 # = upgrade head
#   infrastructure/scripts/migrate.sh current
#   infrastructure/scripts/migrate.sh history
#
# The URL is read by apps/api/migrations/env.py from the environment and is never printed.
# Downgrades are destructive and require `-x allow_destructive=true`; never on production
# without owner approval.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ini="${repo_root}/apps/api/alembic.ini"

if [[ ! -f "$ini" ]]; then
  echo "error: ${ini} not found (migrations are owned by the PostgreSQL workstream)." >&2
  exit 1
fi
if [[ -z "${PONKI_MIGRATIONS_DATABASE_URL:-}" ]]; then
  echo "error: PONKI_MIGRATIONS_DATABASE_URL is not set (migrator role, DDL)." >&2
  exit 1
fi
if [[ "$*" == *downgrade* && "${PONKI_ALLOW_DOWNGRADE:-}" != "1" ]]; then
  echo "error: downgrade is destructive; set PONKI_ALLOW_DOWNGRADE=1 on disposable databases." >&2
  exit 1
fi

cd "$repo_root"
if [[ $# -eq 0 ]]; then
  set -- upgrade head
fi
exec uv run --package ponki-api --group migrations alembic -c "$ini" "$@"
