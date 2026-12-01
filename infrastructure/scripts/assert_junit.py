"""Fail CI when a JUnit report shows that required tests did not really run.

``pytest`` skips PostgreSQL tests when ``PONKI_TEST_DATABASE_URL`` is missing. In CI that would
turn the persistence suite green without exercising PostgreSQL, so this script fails if any
skipped test's reason matches ``--forbid-skip`` or if fewer than ``--min-tests`` ran.

Usage::

    python infrastructure/scripts/assert_junit.py report.xml \\
        --forbid-skip PONKI_TEST_DATABASE_URL --min-tests 1
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def evaluate(report: Path, forbid_skip: list[str], min_tests: int) -> list[str]:
    root = ET.parse(report).getroot()  # noqa: S314 - trusted, locally generated file
    cases = list(root.iter("testcase"))
    errors: list[str] = []
    if len(cases) < min_tests:
        errors.append(f"only {len(cases)} tests in report (expected >= {min_tests})")
    for case in cases:
        for skipped in case.findall("skipped"):
            reason = f"{skipped.get('message', '')} {skipped.text or ''}"
            if any(pattern in reason for pattern in forbid_skip):
                name = f"{case.get('classname')}::{case.get('name')}"
                errors.append(f"required test was skipped: {name} ({reason.strip()})")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--forbid-skip", action="append", default=[])
    parser.add_argument("--min-tests", type=int, default=1)
    args = parser.parse_args(argv)
    errors = evaluate(args.report, args.forbid_skip, args.min_tests)
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"{args.report}: required tests ran")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
