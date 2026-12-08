"""Enforce dependency boundaries between runtime, migrations and local worker (ADR-0003/0004).

Reads ``uv.lock`` (no network, no install) and computes the transitive *runtime* closure of
each workspace member, excluding dependency groups:

- ``ponki-contracts`` must stay pure Python + Pydantic (it runs inside Pyodide).
- ``ponki-api`` runtime (what Pywrangler vendors) must not pull migration, server or
  development tooling.
- ``ponki-worker`` must never depend on the API, asyncpg or any database driver.

Usage::

    python infrastructure/scripts/check_dependency_boundaries.py [uv.lock]
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_DB_DRIVERS = {
    "asyncpg",
    "psycopg",
    "psycopg2",
    "psycopg-binary",
    "pg8000",
    "sqlalchemy",
    "alembic",
    "greenlet",
}
_DB_AND_SERVER = _DB_DRIVERS | {"uvicorn"}
_DEV_TOOLS = {"pytest", "pytest-asyncio", "ruff", "workers-py", "httpx2"}

# member -> packages forbidden anywhere in its runtime closure.
# ponki-worker legitimately pulls uvicorn transitively through the official ``mcp`` SDK
# (Streamable HTTP transport) while still strictly forbidding DB drivers and ponki-api.
FORBIDDEN: Mapping[str, frozenset[str]] = {
    "ponki-contracts": frozenset(
        _DB_AND_SERVER | _DEV_TOOLS | {"fastapi", "starlette", "httpx", "ponki-api"}
    ),
    "ponki-api": frozenset(
        (_DB_AND_SERVER - {"asyncpg"}) | _DEV_TOOLS | {"httpx", "typer", "rich", "ponki-worker"}
    ),
    "ponki-worker": frozenset(_DB_DRIVERS | _DEV_TOOLS | {"fastapi", "ponki-api"}),
}

# Runtime closure of the contracts package must be exactly this set (plus itself).
CONTRACTS_ALLOWED = frozenset(
    {"pydantic", "pydantic-core", "annotated-types", "typing-extensions", "typing-inspection"}
)


def _normalize(name: str) -> str:
    return name.lower().replace("_", "-").replace(".", "-")


def load_runtime_graph(lock_path: Path) -> dict[str, set[str]]:
    """Map each locked package to its *runtime* dependencies (groups and extras ignored)."""
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    graph: dict[str, set[str]] = {}
    for package in data.get("package", []):
        deps = {_normalize(dep["name"]) for dep in package.get("dependencies", [])}
        graph[_normalize(package["name"])] = deps
    return graph


def runtime_closure(graph: Mapping[str, Iterable[str]], root: str) -> set[str]:
    seen: set[str] = set()
    stack = [_normalize(root)]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(graph.get(current, ()))
    seen.discard(_normalize(root))
    return seen


def check(graph: Mapping[str, Iterable[str]]) -> list[str]:
    errors: list[str] = []
    for member, forbidden in FORBIDDEN.items():
        if member not in graph:
            errors.append(f"{member} not found in uv.lock")
            continue
        leaked = sorted(runtime_closure(graph, member) & forbidden)
        if leaked:
            errors.append(f"{member} runtime pulls forbidden packages: {', '.join(leaked)}")
    if "ponki-contracts" in graph:
        extra = sorted(runtime_closure(graph, "ponki-contracts") - CONTRACTS_ALLOWED)
        if extra:
            errors.append(f"ponki-contracts must stay pure Pydantic; extra deps: {extra}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("lock", nargs="?", type=Path, default=REPO_ROOT / "uv.lock")
    args = parser.parse_args(argv)
    errors = check(load_runtime_graph(args.lock))
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print("dependency boundaries OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
