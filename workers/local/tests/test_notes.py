"""Study notes. The agent is simulated: no test here can reach a model."""

import asyncio
import json
import shutil
import subprocess
from datetime import UTC, datetime

import pytest
from rich.console import Console
from typer.testing import CliRunner

from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.agents import AgentPaths, AgentRunner, CodexAdapter, base, codex
from ponki_worker.agents.base import AgentOutput, session_lock
from ponki_worker.credentials import CredentialStore
from ponki_worker.errors import ConfigurationError
from ponki_worker.handlers import HandlerFailedError
from ponki_worker.isolation import SandboxResult
from ponki_worker.notes import NoteCourse, parse_draft, pdf
from ponki_worker.notes.pdf import Document, read_pdf
from ponki_worker.notes.vault import line, safe_name

PAGE = "La tabla de pági-\nnas traduce cada dirección virtual a un marco físico."
QUOTE = "tabla de páginas traduce cada dirección virtual"
FOLDER = "Universidad/SISTEMAS OPERATIVOS 2"


def answer(**changes):
    data = {
        "concepts": [
            {
                "name": "Tabla de páginas",
                "aliases": ["Page table"],
                "claims": [
                    {"text": "Traduce direcciones", "page": 1, "quote": QUOTE},
                    {"text": "Inventada", "page": 1, "quote": "esto no aparece en ningún sitio"},
                ],
                "beyond": "Extra",
                "relations": [{"concept": "TLB", "kind": "requires", "reason": "la acelera"}],
            }
        ],
        "exercises": [{"title": "Traducir", "statement": "Calcula", "steps": ["uno"]}],
        "questions": [
            {
                "question": "¿Qué traduce?",
                "text": "Direcciones",
                "page": 1,
                "quote": QUOTE,
                "concept": "page table",
            }
        ],
    }
    return json.dumps(data | changes, ensure_ascii=False)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "console", Console(width=250, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=250, color_system=None, stderr=True))
    SnapshotStore(tmp_path / "data").save(
        Snapshot(
            taken_at=datetime.now(UTC),
            courses=[Course(id=1, name="SISTEMAS OPERATIVOS 2 Sección A")],
        )
    )

    class Setup:
        vault = tmp_path / "vault"
        reply = answer()
        prompts: list[str] = []  # noqa: RUF012 - one instance per test
        file = tmp_path / "M-1.2.pdf"

        def run(self, *args, stdin="y\n"):
            state = cli.CliState(
                store=CredentialStore(tmp_path / "config"), data_dir=tmp_path / "data"
            )
            argv = ["--api-url", "https://api.test", "notes", *map(str, args)]
            return CliRunner().invoke(cli.app, argv, obj=state, input=stdin)

        def build(self, *args, **kw):
            return self.run("build", 1, self.file, *args, **kw)

        def note(self, path):
            return self.vault / FOLDER / path

    found = Setup()
    found.prompts = []
    found.file.write_bytes(b"%PDF-1.4 one")

    async def fake_run(self, prompt, **_):
        found.prompts.append(prompt)
        return AgentOutput(found.reply)

    async def ready(_):
        return {"opencode": None, "codex": None}

    def extract(*_, **__):
        return subprocess.CompletedProcess([], 0, stdout=(PAGE + "\f").encode())

    monkeypatch.setattr(AgentRunner, "run_local", fake_run)
    monkeypatch.setattr(cli, "agent_problems", ready)
    monkeypatch.setattr(pdf.subprocess, "run", extract)
    assert found.run("configure", "--vault", found.vault).exit_code == 0
    return found


def test_build_writes_linked_drafts_and_checks_quotes(setup):
    result = setup.build("--map", "Primer parcial")
    assert result.exit_code == 0, result.output
    assert "found in the PDF: 2; not found: 1" in result.output
    concept = setup.note("Conceptos/SO2 - Tabla de páginas.md").read_text()
    assert 'estado: "borrador"' in concept
    assert 'verificacion: "sin-verificar"' in concept
    assert concept.count("cita no encontrada") == 1
    assert "- Requiere TLB: la acelera" in concept  # no dangling link
    assert "([[SO2 - Fuente - M-1.2]], p. 1)" in concept
    questions = setup.note("Preguntas/SO2 - Preguntas - M-1.2.md").read_text()
    assert "Concepto: [[SO2 - Tabla de páginas]]" in questions  # resolved through the alias
    study_map = setup.note("SO2 - Mapa - Primer parcial.md").read_text()
    for title in ("Tabla de páginas", "Ejercicio - Traducir", "Preguntas - M-1.2"):
        assert f"[[SO2 - {title}]]" in study_map
    assert "=== PAGE 1 ===" in setup.prompts[0]


def test_nothing_is_sent_without_confirmation(setup):
    assert setup.build(stdin="n\n").exit_code == 1
    assert setup.prompts == []
    assert not setup.vault.exists()


def test_reuse_needs_no_model_and_changes_nothing(setup):
    assert "no saved answer" in setup.build("--reuse").output
    setup.build()
    again = setup.build("--reuse")
    assert again.exit_code == 0
    assert len(setup.prompts) == 1
    assert not any(word in again.output for word in ("created", "updated", "proposed"))


def test_practice_rounds_add_without_replacing(setup):
    assert "build the notes of this PDF first" in setup.build("--practice").output
    setup.build("--map", "P1")
    first = setup.note("Ejercicios/SO2 - Ejercicio - Traducir.md")
    before = first.read_text()
    assert "no saved answer" in setup.build("--practice", "--reuse").output
    setup.reply = answer(
        concepts=[], exercises=[{"title": "Traducir", "statement": "N", "steps": ["x"]}]
    )
    for number in (1, 2):
        result = setup.build("--practice", "--map", "P1")
        assert result.exit_code == 0, result.output
        assert setup.note(f"Ejercicios/SO2 - Ejercicio - Traducir - práctica {number}.md").exists()
        assert setup.note(f"Preguntas/SO2 - Preguntas - M-1.2 - práctica {number}.md").exists()
    assert first.read_text() == before
    assert 'estos ejercicios: ["Calcula", "N"]' in setup.prompts[-1]
    assert "práctica 2]]" in setup.note("SO2 - Mapa - P1.md").read_text()
    assert "created" not in setup.build("--practice", "--reuse", "--map", "P1").output
    assert len(setup.prompts) == 3


def test_a_cut_practice_answer_with_questions_first():
    item = json.loads(answer())
    text = json.dumps(
        {"concepts": [], "questions": item["questions"], "exercises": item["exercises"] * 2}
    )
    draft = parse_draft(text[:-20], practice=True)
    assert [len(x) for x in (draft.questions, draft.exercises)] == [1, 1]


def test_owner_changes_are_never_overwritten(setup):
    setup.build()
    edited = setup.note("Conceptos/SO2 - Tabla de páginas.md")
    edited.write_text("mi versión")
    deleted = setup.note("Ejercicios/SO2 - Ejercicio - Traducir.md")
    deleted.unlink()
    setup.reply = answer(
        questions=[{"question": "¿Otra?", "text": "Sí", "page": 1, "quote": QUOTE}]
    )
    result = setup.build()
    assert edited.read_text() == "mi versión"
    assert not deleted.exists()
    assert "you moved or deleted it" in result.output
    assert len(list(setup.note("Propuestas").iterdir())) == 1
    assert "¿Otra?" in setup.note("Preguntas/SO2 - Preguntas - M-1.2.md").read_text()


def test_another_source_or_the_owners_note_gets_a_proposal(setup):
    own = setup.note("Conceptos/SO2 - page TABLE.md")
    own.parent.mkdir(parents=True)
    own.write_text("mía")
    setup.build()
    assert own.read_text() == "mía"
    assert [p.name for p in own.parent.iterdir()] == [own.name]
    (proposal,) = setup.note("Propuestas").iterdir()
    assert proposal.name.startswith("SO2 - page TABLE (propuesta ")
    assert '"page TABLE"' in setup.prompts[0]


def test_hostile_text_is_inert(setup):
    evil = (
        "<script>x</script> ![[secreto]] [a](https://evil.test) `= dv` <% tp %> \n---\n# T\n"
        "[[x]] ```dataviewjs"
    )
    concept = json.loads(answer())["concepts"][0] | {"name": "../../../x", "beyond": evil}
    concept["relations"][0]["reason"] = evil
    concept["aliases"] = ['a"\nestado: revisada']
    setup.reply = answer(concepts=[concept])
    assert setup.build().exit_code == 0
    (note,) = setup.note("Conceptos").iterdir()
    text = note.read_text()
    for bad in ("<script", "[[secreto", "](http", "`", "<%", "[[x", "://", "\nestado: revisada"):
        assert bad not in text
    assert text.count("\n---\n") == 1
    assert note.resolve().is_relative_to(setup.vault.resolve())


def test_links_out_of_the_vault_are_refused(setup, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    setup.vault.joinpath(FOLDER).mkdir(parents=True)
    setup.note("Ejercicios").symlink_to(outside)
    result = setup.build()
    assert result.exit_code == 1
    assert "outside the vault" in result.output
    assert list(outside.iterdir()) == []


def test_bad_items_are_dropped_one_by_one():
    good = json.loads(answer())["concepts"][0]
    draft = parse_draft("Aquí:\n```json\n" + answer(concepts=[good, {"name": "x"}]) + "\n```")
    assert (len(draft.concepts), draft.rejected) == (1, ["concepts 2: invalid name"])
    assert len(parse_draft(answer(concepts=[good] * 14)).concepts) == 12
    for bad in ("", "hola", "[1]", "{", answer(concepts=[])):
        with pytest.raises(ConfigurationError):
            parse_draft(bad)


def test_a_cut_answer_keeps_its_complete_items():
    whole = answer(exercises=[json.loads(answer())["exercises"][0] | {"concepts": ["a"]}] * 2)
    cut = whole[: whole.index('"questions"') + 40]
    draft = parse_draft("texto " + cut)
    assert [len(x) for x in (draft.concepts, draft.exercises, draft.questions)] == [1, 2, 0]
    assert "cut or malformed" in draft.rejected[0]


def test_quotes_need_length_and_the_right_page():
    document = Document("a", "0", (PAGE, "otra página con bastante texto dentro de ella"))
    assert document.has_quote(1, QUOTE.upper())
    assert not document.has_quote(2, QUOTE)
    assert not document.has_quote(3, QUOTE)
    assert not document.has_quote(1, "tabla")


def test_names():
    assert NoteCourse(1, "LABORATORIO SISTEMAS OPERATIVOS 2 Sección A").prefix == "LSO2"
    assert safe_name("..") == "_"
    assert len(safe_name("é" * 300).encode()) <= 120
    assert line("a < b y 2<3") == "a < b y 2<3"


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="poppler is not installed")
def test_real_extraction(tmp_path):
    stream = (
        b"BT /F1 12 Tf 20 100 Td (" + b"Texto de prueba suficientemente largo. " * 2 + b") Tj ET"
    )
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 900 200]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    body = b"%PDF-1.4\n" + b"".join(
        b"%d 0 obj%s endobj\n" % (n, o) for n, o in enumerate(objects, 1)
    )
    path = tmp_path / "a.pdf"
    path.write_bytes(body + b"trailer<</Root 1 0 R/Size 6>>\n%%EOF")
    document = read_pdf(path)
    assert len(document.pages) == 1
    assert document.has_quote(1, "prueba suficientemente largo")
    path.write_bytes(b"hola")
    with pytest.raises(ConfigurationError, match="not a PDF"):
        read_pdf(path)


# ---------------------------------------------------------------- local agent run


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.setattr(codex, "native_binary", lambda: tmp_path / "pkg" / "bin" / "codex")
    paths = AgentPaths(tmp_path / "config", tmp_path / "data")
    adapter = CodexAdapter(paths)
    adapter.auth_file.parent.mkdir(parents=True)
    adapter.auth_file.write_bytes(b'{"k": "secret-value-0123456789"}')
    return AgentRunner(adapter, paths), adapter, paths


async def test_local_run_keeps_no_log_unless_it_fails(runner, monkeypatch):
    agent, _, paths = runner
    item = {"type": "agent_message", "text": "ok secret-value-0123456789"}
    stdout = json.dumps({"type": "item.completed", "item": item}).encode()
    stdout += b'\n{"type": "turn.completed"}'
    code = 0

    async def run(spec):
        assert spec.workspace_writable is False
        assert len(spec.stdin) == 50_000
        return SandboxResult(code, stdout, b"", False, False, 5)

    monkeypatch.setattr(base, "run_sandboxed", run)
    assert (await agent.run_local("x" * 50_000)).summary == "ok [REDACTED]"
    assert list(paths.logs.iterdir()) == list(paths.runs.iterdir()) == []
    code = 1
    with pytest.raises(HandlerFailedError):
        await agent.run_local("x" * 50_000)
    assert len(list(paths.logs.iterdir())) == 1


async def test_session_is_exclusive_between_holders(runner):
    _, adapter, _ = runner
    async with session_lock(adapter.auth_file):
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.5), session_lock(adapter.auth_file):
                pass
    async with asyncio.timeout(1), session_lock(adapter.auth_file):
        pass
