"""Phase 7 operations tests: ponki doctor and verified backups."""

import io
import json
import tarfile
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes import NotesStore
from ponki_worker.ops import create_backup, restore_backup, run_doctor, verify_backup

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


def _seed_local(tmp_path):
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    vault = tmp_path / "vault"
    config_dir.mkdir(parents=True)
    vault.mkdir(parents=True)

    (config_dir / "telegram.token").write_text("123456:" + "E" * 35 + "\n")
    (config_dir / "telegram.token").chmod(0o600)
    (config_dir / "dashboard.token").write_text("x" * 40 + "\n")
    (config_dir / "dashboard.token").chmod(0o600)

    SnapshotStore(data_dir).save(
        Snapshot(taken_at=NOW - timedelta(hours=1), courses=[Course(id=1, name="SO2")])
    )
    NotesStore(config_dir, data_dir).configure(vault)

    # Irreplaceable data files + transient/downloadable dirs that backup must exclude.
    (data_dir / "classes").mkdir(parents=True)
    (data_dir / "classes" / "notices.json").write_text('{"next":1,"notices":[]}\n')
    (data_dir / "agents" / "logs").mkdir(parents=True)
    (data_dir / "agents" / "logs" / "transient.log").write_text("skip me")
    (data_dir / "models").mkdir(parents=True)
    (data_dir / "models" / "weights.bin").write_bytes(b"0" * 1024)
    return config_dir, data_dir, vault


async def test_doctor_reports_ok_warns_stale_and_fails_open_secrets(tmp_path):
    config_dir, data_dir, _vault = _seed_local(tmp_path)

    async def api_ok() -> bool:
        return True

    async def agents_ok(_paths):
        return {"opencode": None, "codex": "not logged in"}

    ok_results = await run_doctor(
        config_dir,
        data_dir,
        check_api=api_ok,
        check_agents=agents_ok,
        which=lambda name: f"/usr/bin/{name}",
        now=lambda: NOW,
    )
    assert all(r.status == "ok" for r in ok_results)

    # Open permissions on a secret -> FAIL.
    (config_dir / "telegram.token").chmod(0o644)
    # Stale snapshot -> WARN.
    SnapshotStore(data_dir).save(
        Snapshot(taken_at=NOW - timedelta(hours=20), courses=[Course(id=1, name="SO2")])
    )
    bad_results = await run_doctor(
        config_dir,
        data_dir,
        check_api=api_ok,
        check_agents=agents_ok,
        which=lambda name: None if name == "ffmpeg" else f"/usr/bin/{name}",
        now=lambda: NOW,
    )
    by_name = {r.name: r for r in bad_results}
    assert by_name["Secret permissions"].status == "fail"
    assert "telegram.token" in by_name["Secret permissions"].detail
    assert by_name["UEDi snapshot"].status == "warn"
    assert "Stale" in by_name["UEDi snapshot"].detail
    assert by_name["Host binaries"].status == "warn"
    assert "ffmpeg" in by_name["Host binaries"].detail


def test_backup_create_verify_restore_and_reject_tampering(tmp_path):
    _config_dir, data_dir, _vault = _seed_local(tmp_path)
    archive = tmp_path / "out" / "ponki-backup.tar.gz"

    summary = create_backup(data_dir, archive, now=NOW)
    assert archive.is_file()
    assert archive.stat().st_mode & 0o077 == 0
    assert summary.file_count == 2  # snapshot.json + notices.json (not logs, not config secrets)

    verified = verify_backup(archive)
    assert verified.ok is True
    assert verified.file_count == 2
    assert verified.problems == ()

    # Confirm no secret from config_dir and no transient/model files entered the archive.
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
    assert all("telegram.token" not in name for name in names)
    assert all("transient.log" not in name for name in names)
    assert all("weights.bin" not in name for name in names)

    # Restore into empty directory succeeds with 0600 permissions.
    restored = tmp_path / "restored-data"
    done = restore_backup(archive, restored)
    assert done.ok is True
    assert (restored / "classes" / "notices.json").read_text() == '{"next":1,"notices":[]}\n'
    assert (restored / "classes" / "notices.json").stat().st_mode & 0o077 == 0

    # Refuses non-empty target unless overwrite=True.
    with pytest.raises(ConfigurationError, match="not empty"):
        restore_backup(archive, restored, overwrite=False)
    restore_backup(archive, restored, overwrite=True)

    # Tampered archive (checksum mismatch) is rejected by verify and restore.
    tampered = tmp_path / "tampered.tar.gz"
    with tarfile.open(archive, "r:gz") as src, tarfile.open(tampered, "w:gz") as dst:
        for member in src.getmembers():
            raw = src.extractfile(member).read()
            if member.name.endswith("notices.json"):
                raw = b'{"next":99,"notices":[]}\n'
                member.size = len(raw)
            dst.addfile(member, io.BytesIO(raw))
    bad = verify_backup(tampered)
    assert bad.ok is False
    assert any("checksum mismatch" in p for p in bad.problems)
    with pytest.raises(ConfigurationError, match="verification failed"):
        restore_backup(tampered, tmp_path / "bad-target")

    # Tar-slip path traversal inside manifest/archive is rejected.
    evil = tmp_path / "evil.tar.gz"
    manifest = json.dumps(
        {
            "version": 1,
            "created_at": NOW.isoformat(),
            "files": [{"path": "../pwn", "size": 1, "sha256": "0" * 64}],
        }
    ).encode()
    with tarfile.open(evil, "w:gz") as dst:
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        dst.addfile(info, io.BytesIO(manifest))
        bad_member = tarfile.TarInfo("data/../pwn")
        bad_member.size = 1
        dst.addfile(bad_member, io.BytesIO(b"x"))
    evil_check = verify_backup(evil)
    assert evil_check.ok is False
    assert any("unsafe" in p for p in evil_check.problems)


def test_cli_doctor_and_backup_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    config_dir, data_dir, _vault = _seed_local(tmp_path)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health"
        return httpx.Response(200, json={"status": "ok"})

    def invoke(*args: str, stdin: str | None = None):
        state = cli.CliState(
            transport=httpx.MockTransport(handle),
            store=CredentialStore(config_dir),
            data_dir=data_dir,
        )
        return CliRunner().invoke(
            cli.app, ["--api-url", "https://api.test", *args], obj=state, input=stdin
        )

    doc_ok = invoke("doctor")
    assert doc_ok.exit_code == 0, doc_ok.output
    assert "Reachable (/health ok)" in doc_ok.output

    # Open secret causes doctor to exit 1.
    (config_dir / "dashboard.token").chmod(0o644)
    doc_fail = invoke("doctor", "--offline")
    assert doc_fail.exit_code == 1
    assert "dashboard.token" in doc_fail.output

    # Backup create -> verify -> restore via CLI.
    archive = tmp_path / "cli-backup.tar.gz"
    created = invoke("backup", "create", "--output", str(archive))
    assert created.exit_code == 0, created.output
    assert archive.is_file()

    verified = invoke("backup", "verify", str(archive))
    assert verified.exit_code == 0, verified.output
    assert "Verified 2 file(s)" in verified.output

    restored = invoke("backup", "restore", str(archive), "--overwrite", stdin="y\n")
    assert restored.exit_code == 0, restored.output
    assert "Backup restored" in restored.output
