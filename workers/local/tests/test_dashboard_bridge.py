"""Loopback local academic bridge tests (ADR-0025)."""

from datetime import UTC, datetime

import httpx
import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.academic.alerts import LOCAL
from ponki_worker.academic.sync import Assignment, Event, Grade
from ponki_worker.classes.notices import Notice, NoticeStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.dashboard import (
    DashboardBridgeServer,
    LocalAcademicData,
    load_bridge_token,
    resolve_origins,
)
from ponki_worker.errors import ConfigurationError
from ponki_worker.notes import NotesStore

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
FOLDER = "Universidad/SISTEMAS OPERATIVOS 2"
BOT_TOKEN = "123456:" + "D" * 35


def _seed(tmp_path):
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir(parents=True)
    # Telegram configured with a real-looking token; bridge must NEVER return it!
    (config_dir / "telegram.token").write_text(BOT_TOKEN + "\n")
    (config_dir / "telegram.json").write_text('{"chat_id": 999}')
    for name in ("telegram.token", "telegram.json"):
        (config_dir / name).chmod(0o600)

    mon = datetime(2026, 12, 7, 23, 59, tzinfo=LOCAL)
    thu = datetime(2026, 12, 10, 7, 0, tzinfo=LOCAL)
    SnapshotStore(data_dir).save(
        Snapshot(
            taken_at=NOW,
            courses=[
                Course(
                    id=1,
                    name="SISTEMAS OPERATIVOS 2 Sección A",
                    assignments=[
                        Assignment(id=10, name="Hoja de trabajo 3", due=mon, status="new"),
                    ],
                    grades=[Grade(id=1, name="Parcial 1", grade="85.00", maximum=100)],
                )
            ],
            events=[
                Event(
                    id=20,
                    name="Corto 2",
                    course="SISTEMAS OPERATIVOS 2 Sección A",
                    module="quiz",
                    when=thu,
                )
            ],
        )
    )
    NoticeStore(data_dir).add(
        [
            # Duplicate of Hoja de trabajo 3 -> deduplicated in /local/tasks & /local/calendar.
            Notice(
                id="dup1",
                course="SO2",
                kind="entrega",
                what="Hoja de trabajo 3",
                when=datetime(2026, 12, 7, 8, 0, tzinfo=LOCAL),
                timed=False,
                source="live-1",
                minute=20,
                quote="la hoja de trabajo tres se entrega el lunes",
            ),
            # Distinct exam -> shown in tasks and calendar.
            Notice(
                id="ex1",
                course="SO2",
                kind="examen",
                what="Segundo parcial",
                when=datetime(2026, 12, 12, 8, 0, tzinfo=LOCAL),
                timed=True,
                source="live-1",
                minute=40,
                quote="el segundo parcial es el doce de diciembre",
            ),
        ]
    )

    store = NotesStore(config_dir, data_dir)
    vault = tmp_path / "vault"
    store.configure(vault)
    base = vault / FOLDER
    (base / "Conceptos").mkdir(parents=True)
    (base / "Fuentes").mkdir(parents=True)
    (base / "Conceptos" / "SO2 - Paginación.md").write_text(
        '---\ntipo: "concepto"\nestado: "revisada"\nverificacion: "citas-encontradas"\n---\n'
        "# Paginación\n- Divide memoria ([[SO2 - Fuente - M-1]], p. 1)\n",
        encoding="utf-8",
    )
    (base / "Conceptos" / "SO2 - TLB.md").write_text(
        '---\ntipo: "concepto"\nestado: "borrador"\nverificacion: "sin-verificar"\n---\n'
        "# TLB\n- Acelera traducciones ([[SO2 - Fuente - M-1]], p. 1)\n\n"
        "## Relaciones\n\n- Requiere [[SO2 - Paginación]]: traduce marcos\n",
        encoding="utf-8",
    )
    (base / "Fuentes" / "SO2 - Fuente - M-1.md").write_text(
        '---\ntipo: "fuente"\nestado: "borrador"\narchivo: "M-1.pdf"\npaginas: 5\n---\n# M-1.pdf\n',
        encoding="utf-8",
    )
    return config_dir, data_dir


def test_bridge_token_permissions_and_origin_validation(tmp_path):
    with pytest.raises(ConfigurationError, match="no dashboard bridge token"):
        load_bridge_token(tmp_path)
    token = load_bridge_token(tmp_path, create=True)
    assert len(token) >= 32
    path = tmp_path / "dashboard.token"
    assert path.stat().st_mode & 0o077 == 0
    assert load_bridge_token(tmp_path) == token

    path.chmod(0o644)
    with pytest.raises(ConfigurationError, match="must be private"):
        load_bridge_token(tmp_path)

    origins = resolve_origins(["https://ponki-dashboard.vercel.app/"])
    assert "https://ponki-dashboard.vercel.app" in origins
    assert "http://127.0.0.1:5173" in origins
    with pytest.raises(ConfigurationError, match="invalid origin"):
        resolve_origins(["*"])


async def test_loopback_bridge_security_and_all_read_only_endpoints(tmp_path):
    config_dir, data_dir = _seed(tmp_path)
    token = load_bridge_token(config_dir, create=True)
    allowed_origin = "https://ponki-dashboard.vercel.app"

    async def fake_agents(_paths):
        return {"codex": "not logged in", "opencode": None}

    data = LocalAcademicData(config_dir, data_dir, now=lambda: NOW, check_agents=fake_agents)
    server = DashboardBridgeServer(
        data=data,
        token=token,
        port=0,
        allowed_origins=resolve_origins([allowed_origin]),
    )
    port = await server.start()
    base = f"http://127.0.0.1:{port}"
    auth = {"Authorization": f"Bearer {token}", "Origin": allowed_origin}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # DNS rebinding host check -> 403
            bad_host = await client.get(
                f"{base}/local/health",
                headers={"Host": "evil.test", "Authorization": auth["Authorization"]},
            )
            assert bad_host.status_code == 403

            # Unlisted origin -> 403
            bad_origin = await client.get(
                f"{base}/local/health",
                headers={"Authorization": auth["Authorization"], "Origin": "https://evil.test"},
            )
            assert bad_origin.status_code == 403

            # Preflight OPTIONS for allowlisted HTTPS dashboard -> 204 with PNA header
            preflight = await client.options(
                f"{base}/local/courses",
                headers={"Origin": allowed_origin},
            )
            assert preflight.status_code == 204
            assert preflight.headers["access-control-allow-origin"] == allowed_origin
            assert preflight.headers["access-control-allow-private-network"] == "true"

            # Non-GET refused (read-only) -> 405
            post_resp = await client.post(f"{base}/local/health", headers=auth)
            assert post_resp.status_code == 405

            # Missing/wrong token -> 401
            unauth = await client.get(f"{base}/local/health", headers={"Origin": allowed_origin})
            assert unauth.status_code == 401

            # 1. /local/health
            health = await client.get(f"{base}/local/health", headers=auth)
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            # 2. /local/courses
            courses = (await client.get(f"{base}/local/courses", headers=auth)).json()
            assert len(courses["courses"]) == 1
            so2 = courses["courses"][0]
            assert so2["prefix"] == "SO2"
            assert so2["knowledge"]["concepts_total"] == 2
            assert so2["knowledge"]["concepts_reviewed"] == 1
            assert so2["grades"][0]["grade"] == "85.00"

            # 3. /local/tasks (deduplicated!)
            tasks = (await client.get(f"{base}/local/tasks", headers=auth)).json()
            titles = [t["title"] for t in tasks["tasks"]]
            assert titles.count("Hoja de trabajo 3") == 1
            assert "Segundo parcial" in titles
            assert len(tasks["deduplicated_notices"]) == 1

            # 4. /local/calendar (includes weekly plan)
            cal = (await client.get(f"{base}/local/calendar", headers=auth)).json()
            assert not cal["weekly_plan"]["is_empty"]
            assert "Plan de estudio" in cal["weekly_plan"]["text"]
            assert any(e["title"] == "Corto 2" for e in cal["events"])

            # 5. /local/knowledge (topological study order)
            know = (await client.get(f"{base}/local/knowledge", headers=auth)).json()
            concept_names = [c["name"] for c in know["courses"][0]["concepts"]]
            assert concept_names == ["Paginación", "TLB"]
            assert know["courses"][0]["gaps"]["unverified_concepts"] == ["SO2 - TLB"]

            # 6. /local/integrations (never leaks secrets!)
            integ_resp = await client.get(f"{base}/local/integrations", headers=auth)
            assert integ_resp.status_code == 200
            assert BOT_TOKEN not in integ_resp.text
            integ = integ_resp.json()
            assert integ["telegram"]["configured"] is True
            assert integ["agents"]["opencode"]["ready"] is True
            assert integ["agents"]["codex"]["ready"] is False

            # Unknown path -> 404
            missing = await client.get(f"{base}/local/nope", headers=auth)
            assert missing.status_code == 404
    finally:
        await server.close()


def test_cli_dashboard_token(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    state = cli.CliState(store=CredentialStore(tmp_path / "config"), data_dir=tmp_path / "data")
    res = CliRunner().invoke(
        cli.app, ["--api-url", "https://api.test", "dashboard", "token"], obj=state
    )
    assert res.exit_code == 0, res.output
    token = res.output.strip()
    assert len(token) >= 32
    assert (tmp_path / "config" / "dashboard.token").read_text().strip() == token
