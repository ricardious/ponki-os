"""The API deploy stops while the production database is behind the code."""

import pytest
from alembic.script import ScriptDirectory


@pytest.fixture
def head(schema_check):
    return ScriptDirectory(str(schema_check.MIGRATIONS)).get_current_head()


def test_only_the_matching_revision_may_deploy(schema_check, head, monkeypatch, capsys):
    monkeypatch.setenv(schema_check.VARIABLE, f" {head}\n")
    assert schema_check.main() == 0
    monkeypatch.delenv(schema_check.VARIABLE)
    assert schema_check.main() == 1
    assert "not set" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("recorded", "expected"), [("0005", "pending: 0006, 0007"), ("9999", "not a revision")]
)
def test_pending_or_unknown_revisions_stop_it(schema_check, head, recorded, expected):
    reason = schema_check.problem(recorded) or ""
    assert expected in reason
    assert f"--body {head}" in reason
