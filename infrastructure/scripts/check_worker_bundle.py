"""Verify the Pyodide bundle vendored by ``pywrangler sync`` for apps/api.

Checks (ADR-0003, WORKSTREAMS 04):

1. ``ponki_contracts`` is vendored as real ``.py`` files identical to the workspace source,
   not as an editable ``.pth`` pointing to the host filesystem.
2. No CPython-only or development distribution leaks into the Worker (Alembic, SQLAlchemy,
   uvicorn, pytest, the local worker, ...).
3. The vendored size stays below the Workers script size limit, with a warning margin.

Standard library only. Usage::

    python infrastructure/scripts/check_worker_bundle.py [apps/api/python_modules]
"""

from __future__ import annotations

import argparse
import filecmp
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODULES = REPO_ROOT / "apps" / "api" / "python_modules"
CONTRACTS_SRC = REPO_ROOT / "packages" / "contracts" / "src" / "ponki_contracts"

# Top-level import names that must never be vendored into the Worker.
FORBIDDEN_MODULES = frozenset(
    {
        "alembic",
        "sqlalchemy",
        "greenlet",
        "psycopg",
        "uvicorn",
        "httpx",
        "httpx2",
        "pytest",
        "_pytest",
        "ruff",
        "pywrangler",
        "typer",
        "rich",
        "ponki_worker",
        "playwright",
    }
)

# Workers script size limit (Free and Paid): 64 MiB uncompressed. Warn well before it.
SIZE_LIMIT_BYTES = 64 * 1024 * 1024
SIZE_WARN_BYTES = 48 * 1024 * 1024


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    total_bytes: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


def _check_contracts(modules: Path, contracts_src: Path, report: Report) -> None:
    vendored = modules / "ponki_contracts"
    if not vendored.is_dir():
        report.errors.append(f"{vendored} is missing: ponki_contracts was not vendored")
        return
    expected = sorted(p.name for p in contracts_src.glob("*.py"))
    actual = sorted(p.name for p in vendored.glob("*.py"))
    if not expected:
        report.errors.append(f"no source files found in {contracts_src}")
        return
    missing = sorted(set(expected) - set(actual))
    if missing:
        report.errors.append(f"vendored ponki_contracts lacks: {', '.join(missing)}")
    for name in sorted(set(expected) & set(actual)):
        if (vendored / name).is_symlink():
            report.errors.append(f"ponki_contracts/{name} is a symlink, not a real file")
        elif not filecmp.cmp(contracts_src / name, vendored / name, shallow=False):
            report.errors.append(f"ponki_contracts/{name} differs from the workspace source")


def _check_editable_leftovers(modules: Path, report: Report) -> None:
    for pth in modules.glob("*.pth"):
        content = pth.read_text(encoding="utf-8", errors="replace")
        if "ponki" in pth.name.lower() or "__editable__" in pth.name or "ponki" in content:
            report.errors.append(
                f"editable install leaked into the bundle: {pth.name} "
                "(run pywrangler through infrastructure/scripts/pywrangler.sh)"
            )
    for leftover in modules.glob("__editable__*"):
        report.errors.append(f"editable finder leaked into the bundle: {leftover.name}")


def _check_forbidden(modules: Path, report: Report) -> None:
    for entry in modules.iterdir():
        name = entry.name.removesuffix(".py")
        if entry.name.endswith(".dist-info"):
            name = entry.name.split("-", 1)[0]
        if name.lower().replace("-", "_") in FORBIDDEN_MODULES:
            report.errors.append(f"forbidden (CPython/dev-only) module vendored: {entry.name}")


def _check_size(modules: Path, report: Report) -> None:
    total = sum(p.stat().st_size for p in modules.rglob("*") if p.is_file() and not p.is_symlink())
    report.total_bytes = total
    if total >= SIZE_LIMIT_BYTES:
        report.errors.append(f"vendored size {total / 2**20:.1f} MiB >= 64 MiB Workers limit")
    elif total >= SIZE_WARN_BYTES:
        report.warnings.append(f"vendored size {total / 2**20:.1f} MiB is close to 64 MiB")


def check_bundle(modules: Path, contracts_src: Path = CONTRACTS_SRC) -> Report:
    report = Report()
    if not modules.is_dir():
        report.errors.append(f"{modules} does not exist: run `pywrangler.sh sync` first")
        return report
    _check_contracts(modules, contracts_src, report)
    _check_editable_leftovers(modules, report)
    _check_forbidden(modules, report)
    _check_size(modules, report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("modules", nargs="?", type=Path, default=DEFAULT_MODULES)
    args = parser.parse_args(argv)
    report = check_bundle(args.modules)
    for warning in report.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    for error in report.errors:
        print(f"error: {error}", file=sys.stderr)
    if report.ok:
        print(f"worker bundle OK ({report.total_bytes / 2**20:.1f} MiB vendored)")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
