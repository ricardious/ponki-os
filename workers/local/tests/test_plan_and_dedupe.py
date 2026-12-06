"""Class/UEDi date deduplication and weekly study plan (ADR-0023)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.academic.alerts import (
    LOCAL,
    AlertState,
    AlertStore,
    covered_by_uedi,
    format_summary,
    iso_week,
    plan_due,
    reminders,
    unmatched_notices,
)
from ponki_worker.academic.sync import Assignment, Event
from ponki_worker.agents.base import AgentOutput
from ponki_worker.bot import Bot, BotStore, academic_context
from ponki_worker.classes.notices import Notice, NoticeStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.notes import (
    NoteCourse,
    NotesStore,
    build_weekly_plan,
    course_upcoming,
    format_weekly_plan,
)
from ponki_worker.telegram import TelegramConfig, TelegramSender

BOT_TOKEN = "123456:" + "C" * 35
FOLDER = "Universidad/SISTEMAS OPERATIVOS 2"
NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)  # Sunday 09:00 Guatemala


def _notice(
    what: str,
    when: datetime,
    *,
    course: str = "SO2",
    kind: str = "entrega",
    timed: bool = False,
    number: int = 1,
) -> Notice:
    return Notice(
        number=number,
        id=f"n-{number}",
        course=course,
        kind=kind,  # type: ignore[arg-type]
        what=what,
        when=when,
        timed=timed,
        source="live-20261205-0800",
        minute=30,
        quote="cita literal suficientemente larga de la clase",
    )


def _snapshot() -> Snapshot:
    mon_night = datetime(2026, 12, 7, 23, 59, tzinfo=LOCAL)
    tue_midnight = datetime(2026, 12, 8, 0, 0, tzinfo=LOCAL)
    thu_morning = datetime(2026, 12, 10, 7, 0, tzinfo=LOCAL)
    return Snapshot(
        taken_at=NOW,
        courses=[
            Course(
                id=1,
                name="SISTEMAS OPERATIVOS 2 Sección A",
                assignments=[
                    Assignment(id=10, name="Hoja de trabajo 3", due=mon_night, status="new"),
                    Assignment(id=11, name="HT 4", due=mon_night, status="submitted"),
                    Assignment(id=12, name="Pr-2", due=tue_midnight, status="new"),
                    Assignment(id=13, name="Tarea 1", due=thu_morning, status="new"),
                ],
            ),
            Course(
                id=2,
                name="LABORATORIO SISTEMAS OPERATIVOS 2 Sección A",
                assignments=[
                    Assignment(id=20, name="Hoja 1", due=mon_night, status="new"),
                ],
            ),
        ],
        events=[
            Event(
                id=30,
                name="Parcial 1",
                course="SISTEMAS OPERATIVOS 2 Sección A",
                module="quiz",
                when=thu_morning,
            ),
            Event(
                id=31,
                name="Quiz 1",
                course="SISTEMAS OPERATIVOS 2 Sección A",
                module="quiz",
                when=mon_night,
            ),
        ],
    )


# ---------------------------------------------------------------- deduplication


def test_deduplication_matches_equivalent_uedi_items():
    snap = _snapshot()
    mon = datetime(2026, 12, 7, 8, 0, tzinfo=LOCAL)
    thu = datetime(2026, 12, 10, 7, 0, tzinfo=LOCAL)

    same_title = _notice("Hoja de trabajo 3", mon, number=1)
    assert covered_by_uedi(same_title, snap) == "Hoja de trabajo 3"

    # Abbreviation + already submitted in UEDi -> also covered so it stops nagging.
    abbrev_submitted = _notice(
        "Hoja de trabajo 4", mon, course="SISTEMAS OPERATIVOS 2 - Sección A", number=2
    )
    assert covered_by_uedi(abbrev_submitted, snap) == "HT 4"

    # Adjacent day (Mon 08:00 untimed vs Tue 00:00) with matching abbreviation + number.
    adjacent = _notice("Práctica 2", mon, kind="tarea", number=3)
    assert covered_by_uedi(adjacent, snap) == "Pr-2"

    # Ordinal exam vs quiz event ("Primer parcial" == "Parcial 1").
    parcial = _notice("Primer parcial", thu, kind="examen", timed=True, number=4)
    assert covered_by_uedi(parcial, snap) == "Parcial 1"

    assert unmatched_notices(snap, [same_title, abbrev_submitted, adjacent, parcial]) == []


def test_deduplication_is_conservative_for_distinct_items():
    snap = _snapshot()
    mon = datetime(2026, 12, 7, 8, 0, tzinfo=LOCAL)
    thu = datetime(2026, 12, 10, 7, 0, tzinfo=LOCAL)
    next_mon = datetime(2026, 12, 14, 8, 0, tzinfo=LOCAL)

    cases = [
        # Different number on the same day.
        _notice("Hoja de trabajo 2", mon, number=1),
        # Parcial is NOT a Quiz even with the same number on the same day.
        _notice("Primer parcial", mon, kind="examen", number=2),
        # Final is NOT a Parcial.
        _notice("Examen final", thu, kind="examen", number=3),
        # Different course: SO2 must not match LSO2.
        _notice("Hoja 1", mon, course="SO2", number=4),
        # Same title but 7 days apart.
        _notice("Hoja de trabajo 3", next_mon, number=5),
        # Unrelated nameless deliverable on the same day.
        _notice("Ensayo de lectura", mon, kind="tarea", number=6),
    ]
    for item in cases:
        assert covered_by_uedi(item, snap) is None, f"unexpected match for {item.what}"


def test_deduplication_propagates_to_alerts_summary_bot_and_knowledge():
    snap = _snapshot()
    mon = datetime(2026, 12, 7, 8, 0, tzinfo=LOCAL)
    dup = _notice("Hoja de trabajo 3", mon, number=1)
    unique = _notice(
        "Segundo parcial",
        datetime(2026, 12, 12, 8, 0, tzinfo=LOCAL),
        kind="examen",
        number=2,
    )

    due = reminders(snap, AlertState(), datetime(2026, 12, 7, 6, 0, tzinfo=LOCAL), [dup])
    assert all(item.kind != "class" for _, item in due)

    summary = format_summary(snap, NOW, notices=[dup, unique])
    assert summary.count("Hoja de trabajo 3") == 1
    assert "Segundo parcial (anunciado en clase)" in summary

    ctx = academic_context(snap, NOW, grades=False, notices=[dup, unique])
    assert "#1 Entrega: Hoja de trabajo 3" not in ctx
    assert "#2 Examen: Segundo parcial" in ctx

    so2 = NoteCourse(1, "SISTEMAS OPERATIVOS 2 Sección A")
    upcoming = course_upcoming(so2, snap, [dup, unique], NOW)
    assert sum(1 for u in upcoming if "Hoja de trabajo 3" in u.title) == 1
    assert any(u.title == "Segundo parcial" and u.source == "Clase" for u in upcoming)


# ---------------------------------------------------------------- weekly plan


def _seed_vault(store: NotesStore, vault):
    store.configure(vault)
    base = vault / FOLDER
    (base / "Conceptos").mkdir(parents=True)
    (base / "Propuestas").mkdir(parents=True)
    (base / "Fuentes").mkdir(parents=True)
    (base / "Conceptos" / "SO2 - Paginación.md").write_text(
        '---\ntipo: "concepto"\nestado: "borrador"\nverificacion: "citas-encontradas"\n---\n'
        "# Paginación\n- Divide memoria ([[SO2 - Fuente - M-1]], p. 1)\n",
        encoding="utf-8",
    )
    (base / "Conceptos" / "SO2 - Tabla de páginas.md").write_text(
        '---\ntipo: "concepto"\nestado: "borrador"\nverificacion: "sin-verificar"\n---\n'
        "# Tabla de páginas\n- Traduce direcciones ([[SO2 - Fuente - M-1]], p. 1)\n\n"
        "## Relaciones\n\n- Requiere [[SO2 - Paginación]]: base de traducciones\n",
        encoding="utf-8",
    )
    (base / "Fuentes" / "SO2 - Fuente - M-1.md").write_text(
        '---\ntipo: "fuente"\nestado: "borrador"\narchivo: "M-1.pdf"\npaginas: 5\n---\n# M-1.pdf\n',
        encoding="utf-8",
    )
    (base / "Propuestas" / "SO2 - Paginación (propuesta 12345678).md").write_text(
        "propuesta", encoding="utf-8"
    )


def test_weekly_plan_prioritizes_exams_includes_vault_gaps_and_dedupes(tmp_path):
    store = NotesStore(tmp_path / "config", tmp_path / "data")
    _seed_vault(store, tmp_path / "vault")

    snap = Snapshot(
        taken_at=NOW,
        courses=[
            Course(
                id=1,
                name="SISTEMAS OPERATIVOS 2 Sección A",
                assignments=[
                    Assignment(
                        id=10,
                        name="Hoja de trabajo 3",
                        due=datetime(2026, 12, 8, 23, 59, tzinfo=LOCAL),
                        status="new",
                    )
                ],
            ),
            Course(
                id=2,
                name="COMPILADORES 1 Sección A",
                assignments=[
                    Assignment(
                        id=20,
                        name="Primer parcial",
                        due=datetime(2026, 12, 9, 10, 0, tzinfo=LOCAL),
                        status="new",
                    )
                ],
            ),
        ],
    )
    notices = [
        # Duplicate of SO2 Hoja de trabajo 3 -> should be suppressed.
        _notice(
            "Hoja de trabajo 3",
            datetime(2026, 12, 8, 8, 0, tzinfo=LOCAL),
            course="SO2",
            number=1,
        ),
        # Real exam for SO2 later in the week.
        _notice(
            "Segundo parcial",
            datetime(2026, 12, 11, 7, 0, tzinfo=LOCAL),
            course="SO2",
            kind="examen",
            timed=True,
            number=2,
        ),
    ]

    plan = build_weekly_plan(snap, NOW, notices=notices, store=store)
    assert not plan.is_empty
    # Compiladores exam (Dec 9) comes before SO2 exam (Dec 11).
    assert [c.short_name for c in plan.courses] == ["COMPILADORES 1", "SISTEMAS OPERATIVOS 2"]

    text = format_weekly_plan(snap, NOW, notices=notices, store=store)
    assert text.startswith("📅 Plan de estudio")
    assert "<b>" not in text
    assert text.count("Hoja de trabajo 3") == 2  # once in Fechas clave, once in day schedule
    assert "Sin notas en la bóveda todavía" in text
    assert "⚠️ Verificar citas: Tabla de páginas" in text
    assert "📖 Repasar en orden: Tabla de páginas, Paginación" in text
    assert "📝 Propuestas por revisar: 1" in text
    assert "Sugerencia día por día" in text

    html_text = format_weekly_plan(snap, NOW, notices=notices, store=store, html=True)
    assert html_text.startswith("📅 <b>Plan de estudio</b>")
    assert "<b>Compiladores 1</b>" in html_text
    assert "<b>Sistemas Operativos 2</b>" in html_text


def test_weekly_plan_empty_orphan_and_stale(tmp_path):
    store = NotesStore(tmp_path / "config", tmp_path / "data")
    store.configure(tmp_path / "vault")

    empty = format_weekly_plan(Snapshot(taken_at=NOW, courses=[]), NOW, store=store)
    assert "Semana libre" in empty

    stale_snap = Snapshot(taken_at=NOW - timedelta(hours=20), courses=[])
    orphan = _notice(
        "Parcial único",
        datetime(2026, 12, 10, 8, 0, tzinfo=LOCAL),
        course="REDES 1",
        kind="examen",
        number=1,
    )
    text = format_weekly_plan(stale_snap, NOW, notices=[orphan], store=store)
    assert "Parcial único" in text
    assert "Redes 1" in text
    assert "Datos de hace 20 h" in text


# ---------------------------------------------------------------- schedule, bot & CLI


def test_plan_due_only_once_per_sunday():
    sat = datetime(2026, 12, 5, 10, 0, tzinfo=LOCAL)
    sun_early = datetime(2026, 12, 6, 7, 30, tzinfo=LOCAL)
    sun_ok = datetime(2026, 12, 6, 8, 0, tzinfo=LOCAL)
    next_sun = datetime(2026, 12, 13, 9, 0, tzinfo=LOCAL)

    state = AlertState()
    assert not plan_due(state, sat)
    assert not plan_due(state, sun_early)
    assert plan_due(state, sun_ok)

    sent = AlertState(plan_week=iso_week(sun_ok))
    assert not plan_due(sent, sun_ok + timedelta(hours=2))
    assert plan_due(sent, next_sun)


async def test_bot_plan_command_needs_no_ai(tmp_path):
    sent: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/sendMessage"):
            sent.append(body["text"])
        return httpx.Response(200, json={"ok": True, "result": True})

    store = NotesStore(tmp_path / "config", tmp_path / "data")
    _seed_vault(store, tmp_path / "vault")
    SnapshotStore(tmp_path / "data").save(_snapshot())
    called: list[str] = []

    async def fake_ask(prompt: str) -> AgentOutput:
        called.append(prompt)
        return AgentOutput("nope")

    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=42),
        transport=httpx.MockTransport(handle),
    )
    bot = Bot(
        sender,
        BotStore(tmp_path / "data"),
        SnapshotStore(tmp_path / "data"),
        fake_ask,
        notes=store,
        now=lambda: NOW,
    )
    reply = await bot.answer("/plan")
    assert reply.startswith("📅 Plan de estudio")
    assert "Tabla de páginas" in reply
    assert "/plan" in await bot.answer("/ayuda")
    assert called == []


def test_cli_notes_plan_alerts_plan_and_announced_dedupe(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=250, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=250, color_system=None, stderr=True))
    monkeypatch.setattr(cli, "utcnow", lambda: NOW)
    monkeypatch.setattr(cli, "summary_due", lambda state, now: False)

    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    config_dir.mkdir(parents=True)
    (config_dir / "telegram.token").write_text(BOT_TOKEN + "\n")
    (config_dir / "telegram.json").write_text('{"chat_id": 42}')
    for name in ("telegram.token", "telegram.json"):
        (config_dir / name).chmod(0o600)

    store = NotesStore(config_dir, data_dir)
    _seed_vault(store, tmp_path / "vault")
    SnapshotStore(data_dir).save(_snapshot())
    NoticeStore(data_dir).add(
        [_notice("Hoja de trabajo 3", datetime(2026, 12, 7, 8, 0, tzinfo=LOCAL), number=1)]
    )

    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"ok": True, "result": {}})

    def invoke(*args: str):
        state = cli.CliState(
            transport=httpx.MockTransport(handle),
            store=CredentialStore(config_dir),
            data_dir=data_dir,
        )
        return CliRunner().invoke(cli.app, ["--api-url", "https://api.test", *args], obj=state)

    # classes announced shows "(ya en UEDi: Hoja de trabajo 3)" without deleting the notice.
    announced = invoke("classes", "announced")
    assert announced.exit_code == 0, announced.output
    assert "(ya en UEDi: Hoja de trabajo 3)" in announced.output

    # notes plan prints locally (plain text), --send delivers HTML to Telegram.
    res = invoke("notes", "plan")
    assert res.exit_code == 0, res.output
    assert "📅 Plan de estudio" in res.output
    assert "<b>" not in res.output
    assert sent == []

    res_send = invoke("notes", "plan", "--send")
    assert res_send.exit_code == 0, res_send.output
    assert len(sent) == 1
    assert sent[0]["parse_mode"] == "HTML"
    assert sent[0]["text"].startswith("📅 <b>Plan de estudio</b>")

    # academic alerts --plan --dry-run sends and records nothing (plain text).
    dry = invoke("academic", "alerts", "--plan", "--dry-run")
    assert dry.exit_code == 0, dry.output
    assert "📅 Plan de estudio" in dry.output
    assert "<b>" not in dry.output
    assert len(sent) == 1
    assert not AlertStore(data_dir).path.exists()

    # academic alerts sends the Sunday plan once and records plan_week.
    sent.clear()
    first = invoke("academic", "alerts")
    assert first.exit_code == 0, first.output
    assert any(m["text"].startswith("📅 <b>Plan de estudio</b>") for m in sent)
    assert all(m["parse_mode"] == "HTML" for m in sent)
    assert AlertStore(data_dir).load().plan_week == iso_week(NOW)

    count_after_first = len(sent)
    second = invoke("academic", "alerts")
    assert second.exit_code == 0, second.output
    assert len(sent) == count_after_first
