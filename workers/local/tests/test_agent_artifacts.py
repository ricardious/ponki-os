import os

import pytest

from ponki_contracts.jobs import MAX_ARTIFACTS
from ponki_worker.agents import artifacts
from ponki_worker.agents.artifacts import ArtifactLimitError, collect, verify


@pytest.fixture
def ws(tmp_path):
    path = tmp_path / "ws"
    path.mkdir()
    return path


def test_copies_regular_files_without_execute_bit(ws, tmp_path):
    (ws / "sub").mkdir()
    (ws / "sub" / "run.sh").write_text("x")
    (ws / "sub" / "run.sh").chmod(0o777)
    (ws / "a.md").write_text("hola")
    found, refused = collect(ws, tmp_path / "out")
    assert ([a.name for a in found], refused) == (["a.md", "sub/run.sh"], 0)
    assert (tmp_path / "out/sub/run.sh").stat().st_mode & 0o777 == 0o600
    assert verify(tmp_path / "out", "a.md", found[0].sha256)
    (tmp_path / "out/a.md").write_text("changed")
    assert not verify(tmp_path / "out", "a.md", found[0].sha256)
    assert not verify(tmp_path / "out", "gone", found[0].sha256)


def test_links_and_special_files_are_never_followed(ws, tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "key").write_text("private")
    (ws / "file-link").symlink_to(secret / "key")
    (ws / "dir-link").symlink_to(secret)
    os.mkfifo(ws / "fifo")
    (ws / "bad\nname").write_text("x")
    found, refused = collect(ws, tmp_path / "out")
    assert (found, refused) == ([], 4)
    assert not (tmp_path / "out").exists()


def test_limits_store_nothing(ws, tmp_path, monkeypatch):
    for i in range(MAX_ARTIFACTS + 1):
        (ws / f"{i}").write_text("x")
    with pytest.raises(ArtifactLimitError, match="files"):
        collect(ws, tmp_path / "out")
    for i in range(2, MAX_ARTIFACTS + 1):
        (ws / f"{i}").unlink()
    monkeypatch.setattr(artifacts, "MAX_ARTIFACTS_BYTES", 1)
    with pytest.raises(ArtifactLimitError, match="size"):
        collect(ws, tmp_path / "out")
    assert [p.name for p in tmp_path.iterdir()] == ["ws"]
