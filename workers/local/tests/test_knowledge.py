"""Course knowledge base: study order, source index, review gaps and CLI (ADR-0022)."""

import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.academic.sync import Assignment, Event
from ponki_worker.agents import AgentRunner
from ponki_worker.agents.base import AgentOutput
from ponki_worker.classes.notices import LOCAL, Notice, NoticeStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.notes import (
    ConceptInfo,
    NoteCourse,
    NotesStore,
    course_upcoming,
    matches_course,
    order_concepts,
    parse_frontmatter,
    pdf,
    render_course_map,
    scan_course,
    write_course_map,
)

FOLDER = "Universidad/SISTEMAS OPERATIVOS 2"
PAGE_ONE = (
    "La paginación divide la memoria en marcos. "
    "La tabla de páginas traduce direcciones virtuales. "
    "El TLB guarda traducciones recientes."
)
PAGE_TWO = "Un hilo comparte el espacio de direcciones con otros hilos del mismo proceso."


def _concept(
    title: str,
    *,
    requires: tuple[str, ...] = (),
    part_of: tuple[str, ...] = (),
    estado: str = "borrador",
    verificacion: str = "citas-encontradas",
) -> ConceptInfo:
    return ConceptInfo(
        title=title,
        name=title.removeprefix("SO2 - "),
        estado=estado,
        verificacion=verificacion,
        aliases=(),
        sources=(),
        requires=requires,
        part_of=part_of,
        causes=(),
        contrasts_with=(),
        missing_prereqs=(),
    )


def test_parse_frontmatter_handles_json_and_hand_edited_yaml():
    text = (
        "---\n"
        'tipo: "concepto"\n'
        "estado: revisada\n"
        "verificacion: 'citas-encontradas'\n"
        "aliases:\n"
        "  - Page table\n"
        '  - "Tabla"\n'
        "etiquetas: [so2, memoria]\n"
        "---\n\n"
        "# Tabla de páginas\n"
        "Cuerpo.\n"
    )
    props, body = parse_frontmatter(text)
    assert props["tipo"] == "concepto"
    assert props["estado"] == "revisada"
    assert props["verificacion"] == "citas-encontradas"
    assert props["aliases"] == ["Page table", "Tabla"]
    assert props["etiquetas"] == ["so2", "memoria"]
    assert body.strip().startswith("# Tabla de páginas")

    assert parse_frontmatter("# Solo cuerpo\n") == ({}, "# Solo cuerpo\n")
    assert parse_frontmatter("---\nsin cierre\n") == ({}, "---\nsin cierre\n")


def test_order_concepts_respects_requires_part_of_and_breaks_cycles():
    assert order_concepts([]) == []

    # C requires B, B is part_of A -> A, B, C
    a = _concept("SO2 - Paginación")
    b = _concept("SO2 - Tabla de páginas", part_of=("SO2 - Paginación",))
    c = _concept("SO2 - TLB", requires=("SO2 - Tabla de páginas",))
    ordered = order_concepts([c, b, a])
    assert [x.title for x in ordered] == [
        "SO2 - Paginación",
        "SO2 - Tabla de páginas",
        "SO2 - TLB",
    ]

    # Conflict: A requires B AND B is part_of A -> requires wins (B before A)
    a2 = _concept("SO2 - Memoria virtual", requires=("SO2 - Marco",))
    b2 = _concept("SO2 - Marco", part_of=("SO2 - Memoria virtual",))
    assert [x.title for x in order_concepts([a2, b2])] == [
        "SO2 - Marco",
        "SO2 - Memoria virtual",
    ]

    # Mutual requires cycle -> deterministic tie-break via source_order, every concept once
    x = _concept("SO2 - Deadlock", requires=("SO2 - Espera circular",))
    y = _concept("SO2 - Espera circular", requires=("SO2 - Deadlock",))
    ordered_cycle = order_concepts(
        [y, x], source_order={"SO2 - Deadlock": 0, "SO2 - Espera circular": 1}
    )
    assert [item.title for item in ordered_cycle] == [
        "SO2 - Deadlock",
        "SO2 - Espera circular",
    ]


def test_matches_course_and_course_upcoming():
    so2 = NoteCourse(1, "SISTEMAS OPERATIVOS 2 Sección A")
    lab = NoteCourse(2, "LABORATORIO SISTEMAS OPERATIVOS 2 Sección A")

    assert matches_course("SISTEMAS OPERATIVOS 2 - Sección A", so2)
    assert matches_course("CLASE MAGISTRAL SISTEMAS OPERATIVOS 2 - 2026/12/03 08:50 CST", so2)
    assert matches_course("SO2", so2)
    assert not matches_course("SO2", lab)
    assert matches_course("LSO2", lab)
    assert not matches_course("BASE DE DATOS 1", so2)

    now = datetime(2026, 12, 5, 14, 0, tzinfo=UTC)
    snapshot = Snapshot(
        taken_at=now,
        courses=[
            Course(
                id=1,
                name=so2.name,
                assignments=[
                    Assignment(
                        id=10,
                        name="Hoja de trabajo 2",
                        due=now + timedelta(days=3),
                        status="new",
                    ),
                    Assignment(
                        id=11,
                        name="Ya entregada",
                        due=now + timedelta(days=1),
                        status="submitted",
                    ),
                    Assignment(
                        id=12,
                        name="Pasada",
                        due=now - timedelta(days=1),
                        status="new",
                    ),
                ],
            )
        ],
        events=[
            Event(
                id=20,
                name="Corto 1",
                course=so2.name,
                module="quiz",
                when=now + timedelta(days=2),
            ),
            Event(
                id=21,
                name="Otro curso",
                course=lab.name,
                module="quiz",
                when=now + timedelta(days=1),
            ),
        ],
    )
    notices = [
        Notice(
            number=1,
            id="n1",
            course="SO2",
            kind="examen",
            what="Primer parcial",
            when=datetime(2026, 12, 10, 8, 0, tzinfo=LOCAL),
            timed=False,
            source="live-1",
            minute=15,
            quote="el primer parcial es el diez de diciembre",
        ),
        Notice(
            number=2,
            id="n2",
            course="LSO2",
            kind="entrega",
            what="Práctica 1",
            when=datetime(2026, 12, 6, 23, 59, tzinfo=LOCAL),
            timed=True,
            source="live-2",
            minute=5,
            quote="la práctica uno se entrega mañana",
        ),
    ]
    upcoming = course_upcoming(so2, snapshot, notices, now)
    assert [(u.title, u.source, u.is_exam) for u in upcoming] == [
        ("Corto 1", "UEDi", True),
        ("Hoja de trabajo 2", "UEDi", False),
        ("Primer parcial", "Clase", True),
    ]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=250, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=250, color_system=None, stderr=True))
    now = datetime.now(UTC)
    SnapshotStore(tmp_path / "data").save(
        Snapshot(
            taken_at=now,
            courses=[
                Course(
                    id=1,
                    name="SISTEMAS OPERATIVOS 2 Sección A",
                    assignments=[
                        Assignment(
                            id=101,
                            name="Hoja de memoria",
                            due=now + timedelta(days=5),
                            status="new",
                        )
                    ],
                ),
                Course(id=2, name="COMPILADORES 1 Sección A"),
            ],
        )
    )
    NoticeStore(tmp_path / "data").add(
        [
            Notice(
                id="ex1",
                course="SO2",
                kind="examen",
                what="Primer parcial",
                when=(now + timedelta(days=4)).astimezone(LOCAL),
                timed=True,
                source="d1",
                minute=40,
                quote="el primer parcial entra paginación",
            )
        ]
    )

    class Env:
        vault = tmp_path / "vault"
        config_dir = tmp_path / "config"
        data_dir = tmp_path / "data"
        pdf1 = tmp_path / "M-1.pdf"
        pdf2 = tmp_path / "M-2.pdf"
        reply = ""
        page_text = PAGE_ONE

        def store(self) -> NotesStore:
            return NotesStore(self.config_dir, self.data_dir)

        def run(self, *args, stdin="y\n"):
            state = cli.CliState(store=CredentialStore(self.config_dir), data_dir=self.data_dir)
            argv = ["--api-url", "https://api.test", "notes", *map(str, args)]
            return CliRunner().invoke(cli.app, argv, obj=state, input=stdin)

        def note(self, rel: str):
            return self.vault / FOLDER / rel

    item = Env()
    item.pdf1.write_bytes(b"%PDF-1.4 one")
    item.pdf2.write_bytes(b"%PDF-1.4 two")

    async def fake_run(self, prompt, **_):
        return AgentOutput(item.reply)

    async def ready(_):
        return {"opencode": None, "codex": None}

    def extract(*_, **__):
        return subprocess.CompletedProcess([], 0, stdout=(item.page_text + "\f").encode())

    monkeypatch.setattr(AgentRunner, "run_local", fake_run)
    monkeypatch.setattr(cli, "agent_problems", ready)
    monkeypatch.setattr(pdf.subprocess, "run", extract)
    assert item.run("configure", "--vault", item.vault).exit_code == 0
    return item


def _build_two_partials(env):
    env.page_text = PAGE_ONE
    env.reply = json.dumps(
        {
            "concepts": [
                {
                    "name": "TLB",
                    "claims": [
                        {
                            "text": "Guarda traducciones recientes",
                            "page": 1,
                            "quote": "TLB guarda traducciones recientes",
                        }
                    ],
                    "relations": [
                        {
                            "concept": "Tabla de páginas",
                            "kind": "requires",
                            "reason": "cachea sus entradas",
                        },
                        {
                            "concept": "Caché L1",
                            "kind": "requires",
                            "reason": "opera a una latencia similar",
                        },
                    ],
                },
                {
                    "name": "Tabla de páginas",
                    "claims": [
                        {
                            "text": "Traduce direcciones virtuales",
                            "page": 1,
                            "quote": "tabla de páginas traduce direcciones virtuales",
                        },
                        {
                            "text": "Afirmación sin fuente",
                            "page": 1,
                            "quote": "cita inventada que no aparece",
                        },
                    ],
                    "relations": [
                        {
                            "concept": "Paginación",
                            "kind": "part_of",
                            "reason": "es su estructura principal",
                        }
                    ],
                },
            ],
            "exercises": [
                {
                    "title": "Traducir",
                    "statement": "Traduce 0x10",
                    "steps": ["Busca en TLB"],
                    "concepts": ["Tabla de páginas"],
                }
            ],
            "questions": [
                {
                    "question": "¿Qué hace la tabla?",
                    "text": "Traduce direcciones",
                    "page": 1,
                    "quote": "tabla de páginas traduce direcciones virtuales",
                    "concept": "Tabla de páginas",
                }
            ],
        },
        ensure_ascii=False,
    )
    assert env.run("build", 1, env.pdf1, "--map", "Primer parcial").exit_code == 0

    env.page_text = PAGE_TWO
    env.reply = json.dumps(
        {
            "concepts": [
                {
                    "name": "Hilo",
                    "claims": [
                        {
                            "text": "Comparte espacio de direcciones",
                            "page": 1,
                            "quote": "hilo comparte el espacio de direcciones",
                        }
                    ],
                }
            ],
            "exercises": [],
            "questions": [],
        },
        ensure_ascii=False,
    )
    assert env.run("build", 1, env.pdf2, "--map", "Segundo parcial").exit_code == 0


def test_course_map_orders_concepts_resolves_owner_notes_and_reports_gaps(env):
    _build_two_partials(env)

    # Owner writes their own note for Paginación (referenced by Tabla de páginas) and reviews TLB.
    own = env.note("Conceptos/SO2 - Paginación.md")
    own.write_text("# Paginación\n\nMis apuntes propios.\n", encoding="utf-8")
    tlb = env.note("Conceptos/SO2 - TLB.md")
    tlb.write_text(tlb.read_text().replace('"borrador"', '"revisada"'), encoding="utf-8")
    # Also simulate a pending proposal.
    proposal = env.note("Propuestas/SO2 - Tabla de páginas (propuesta 12345678).md")
    proposal.parent.mkdir(parents=True, exist_ok=True)
    proposal.write_text("propuesta", encoding="utf-8")

    # Partial map stays scoped to Primer parcial (does not include Hilo from Segundo parcial).
    partial_res = env.run("map", 1, "--map", "Primer parcial")
    assert partial_res.exit_code == 0, partial_res.output
    p1_text = env.note("SO2 - Mapa - Primer parcial.md").read_text()
    assert "[[SO2 - Tabla de páginas]]" in p1_text
    assert "[[SO2 - TLB]]" in p1_text
    assert "[[SO2 - Hilo]]" not in p1_text
    assert p1_text.index("1. [[SO2 - Tabla de páginas]]") < p1_text.index("2. [[SO2 - TLB]]")
    assert "⚠️ Citas sin verificar (1): [[SO2 - Tabla de páginas]]" in p1_text
    assert "Conceptos sin ejercicios ni preguntas (1): [[SO2 - TLB]]" in p1_text
    assert "Prerrequisitos sin nota (1): «Caché L1» (requerido por [[SO2 - TLB]])" in p1_text
    assert "Propuestas pendientes" in p1_text
    assert "Primer parcial (Clase)" in p1_text
    assert "Hoja de memoria (UEDi)" in p1_text

    # Whole-course map includes BOTH partials + the owner's own note Paginación, ordered first!
    full_res = env.run("map", 1)
    assert full_res.exit_code == 0, full_res.output
    full_text = env.note("SO2 - Mapa - Curso.md").read_text()
    assert "[[SO2 - Paginación]]" in full_text
    assert "[[SO2 - Hilo]]" in full_text
    study_section = full_text.split("## Conceptos, en orden de estudio", 1)[1]
    assert study_section.index("[[SO2 - Paginación]] — propia") < study_section.index(
        "[[SO2 - Tabla de páginas]]"
    )
    assert study_section.index("[[SO2 - Tabla de páginas]]") < study_section.index("[[SO2 - TLB]]")
    assert "fuentes: [[SO2 - Fuente - M-1]]" in full_text
    assert "fuentes: [[SO2 - Fuente - M-2]]" in full_text

    # Re-running map when nothing changed is a clean no-op.
    again = env.run("map", 1)
    assert again.exit_code == 0, again.output
    assert "Map is already up to date." in again.output


def test_map_never_overwrites_owner_edited_map_and_check_writes_nothing(env):
    _build_two_partials(env)

    # --check on Curso does not create SO2 - Mapa - Curso.md.
    check_res = env.run("map", 1, "--check")
    assert check_res.exit_code == 0, check_res.output
    assert "Check only: nothing was written." in check_res.output
    assert not env.note("SO2 - Mapa - Curso.md").exists()

    # Owner edits Primer parcial map -> refresh writes a proposal instead of overwriting.
    p1_map = env.note("SO2 - Mapa - Primer parcial.md")
    p1_map.write_text("# Mi mapa personalizado\n", encoding="utf-8")
    res = env.run("map", 1, "--map", "Primer parcial")
    assert res.exit_code == 0, res.output
    assert p1_map.read_text() == "# Mi mapa personalizado\n"
    assert "proposed (you changed the original)" in res.output
    proposals = list(env.note("Propuestas").glob("SO2 - Mapa - Primer parcial (propuesta *.md"))
    assert len(proposals) == 1


def test_status_and_unknown_map_and_symlinks_outside_vault(env, tmp_path):
    # Empty vault status
    empty = env.run("status")
    assert empty.exit_code == 0
    assert "No study notes" in empty.output

    _build_two_partials(env)

    # Plant a symlink pointing outside the vault inside Conceptos/; scan must ignore it.
    secret = tmp_path / "secret.md"
    secret.write_text("---\nestado: borrador\n---\n# Secreto\n", encoding="utf-8")
    env.note("Conceptos/SO2 - Secreto.md").symlink_to(secret)

    knowledge = scan_course(env.store(), NoteCourse(1, "SISTEMAS OPERATIVOS 2 Sección A"))
    assert all("Secreto" not in c.title for c in knowledge.concepts)

    # Unknown map name warns and lists available maps without creating a file.
    missing = env.run("map", 1, "--map", "Tercer parcial")
    assert missing.exit_code == 0
    assert "No notes found" in missing.output
    assert "Primer parcial" in missing.output
    assert not env.note("SO2 - Mapa - Tercer parcial.md").exists()

    # Status across all courses and for a single course.
    all_status = env.run("status")
    assert all_status.exit_code == 0, all_status.output
    assert "SISTEMAS OPERATIVOS 2" in all_status.output
    assert "COMPILADORES" not in all_status.output

    one_status = env.run("status", 1, "--map", "Primer parcial")
    assert one_status.exit_code == 0, one_status.output
    assert "Orden de estudio" in one_status.output
    assert "Qué falta repasar" in one_status.output


def test_all_reviewed_and_practiced_shows_clean_status(tmp_path):
    store = NotesStore(tmp_path / "config", tmp_path / "data")
    store.configure(tmp_path / "vault")
    course = NoteCourse(1, "SISTEMAS OPERATIVOS 2 Sección A")
    base = tmp_path / "vault" / FOLDER
    (base / "Conceptos").mkdir(parents=True)
    (base / "Ejercicios").mkdir(parents=True)
    (base / "Fuentes").mkdir(parents=True)
    (base / "Conceptos" / "SO2 - Paginación.md").write_text(
        '---\ntipo: "concepto"\nestado: "revisada"\nverificacion: "citas-encontradas"\n---\n'
        "# Paginación\n- Divide memoria ([[SO2 - Fuente - M-1]], p. 1)\n",
        encoding="utf-8",
    )
    (base / "Ejercicios" / "SO2 - Ejercicio - Uno.md").write_text(
        '---\ntipo: "ejercicio"\nestado: "revisada"\n---\n'
        "# Uno\nConceptos: [[SO2 - Paginación]]\nBasado en [[SO2 - Fuente - M-1]]\n",
        encoding="utf-8",
    )
    (base / "Fuentes" / "SO2 - Fuente - M-1.md").write_text(
        '---\ntipo: "fuente"\nestado: "revisada"\narchivo: "M-1.pdf"\npaginas: 4\n---\n# M-1.pdf\n',
        encoding="utf-8",
    )

    knowledge, report = write_course_map(store, course)
    assert not knowledge.gaps.needs_attention
    assert report.created == ["SO2 - Mapa - Curso"]
    rendered = render_course_map(knowledge)
    assert "Todo revisado y cubierto por ahora." in rendered
    assert "1/1 conceptos revisados" in rendered
