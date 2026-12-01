from pathlib import Path

REPORT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="2">
<testcase classname="a" name="test_ok"/>
{extra}
</testsuite></testsuites>
"""


def _write(tmp_path: Path, extra: str = "") -> Path:
    path = tmp_path / "report.xml"
    path.write_text(REPORT.format(extra=extra))
    return path


def test_clean_report_passes(tmp_path, junit):
    assert junit.evaluate(_write(tmp_path), ["PONKI_TEST_DATABASE_URL"], 1) == []


def test_skipped_postgres_test_fails(tmp_path, junit):
    extra = (
        '<testcase classname="b" name="test_pg">'
        '<skipped message="Skipped: PONKI_TEST_DATABASE_URL not set"/></testcase>'
    )
    errors = junit.evaluate(_write(tmp_path, extra), ["PONKI_TEST_DATABASE_URL"], 1)
    assert len(errors) == 1
    assert "b::test_pg" in errors[0]


def test_unrelated_skip_is_allowed(tmp_path, junit):
    extra = '<testcase classname="c" name="t"><skipped message="windows only"/></testcase>'
    assert junit.evaluate(_write(tmp_path, extra), ["PONKI_TEST_DATABASE_URL"], 1) == []


def test_too_few_tests_fails(tmp_path, junit):
    assert junit.evaluate(_write(tmp_path), [], 5)
