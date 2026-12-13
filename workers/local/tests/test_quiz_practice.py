"""Tests for nightly quiz practice worksheets, local bridge endpoints, Telegram & CLI."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_contracts.quizzes import (
    ContentBlock,
    EvaluationStatus,
    ExecutionStatus,
    GradingSource,
    QuestionOption,
    QuestionStatus,
    QuestionType,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)
from ponki_worker import cli
from ponki_worker.academic import Course, Snapshot, SnapshotStore
from ponki_worker.academic.alerts import (
    LOCAL,
    AlertState,
    practice_reminder_due,
)
from ponki_worker.agents.base import AgentOutput
from ponki_worker.bot import Bot, BotStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.dashboard import (
    DashboardBridgeServer,
    LocalAcademicData,
    load_bridge_token,
    resolve_origins,
)
from ponki_worker.multimodal.cache import MediaCache
from ponki_worker.notes import NotesStore
from ponki_worker.quizzes import cli as quiz_cli
from ponki_worker.quizzes.practice import (
    PracticeAnswer,
    QuizPracticeService,
    QuizPracticeTelegramController,
    format_practice_reminder,
)
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.telegram import TelegramConfig, TelegramSender

BOT_TOKEN = "123456:" + "P" * 35
OWNER_CHAT = 42
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _seed_quiz_run(data_dir: Path, run_id: str = "run-practice-01", quiz_id: str = "42") -> Path:
    store = LocalQuizStore(data_dir)
    ev_dir = store.save_run(
        run_id=run_id,
        target_slug="moodle-lab",
        quiz_id=quiz_id,
        mode="mcp",
        engine="persistent_browser",
        provider="openai",
        model="gpt-4o-mini",
        config={},
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=EvaluationStatus.GRADED,
    )
    cache = MediaCache(ev_dir / "media", attempt_scope=run_id)
    asset = cache.put(TINY_PNG, mime_type="image/png", width=1, height=1)

    q1 = QuizQuestionRecord(
        question_id="q1",
        question_key="qk_11111111",
        question_index=0,
        question_type=QuestionType.SINGLE_CHOICE,
        has_images=True,
        content=[
            ContentBlock(type="text", value="¿Qué estructura evita fragmentación externa?"),
            ContentBlock(
                type="image",
                value="diagram.png",
                mime_type="image/png",
                asset_id=asset.asset_id,
                sha256=asset.sha256,
            ),
        ],
        options=[
            QuestionOption(
                id=0,
                option_key="opt_00000001",
                content=[ContentBlock(type="text", value="Segmentación")],
            ),
            QuestionOption(
                id=1,
                option_key="opt_00000002",
                content=[ContentBlock(type="text", value="Paginación")],
            ),
        ],
    )
    q2 = QuizQuestionRecord(
        question_id="q2",
        question_key="qk_22222222",
        question_index=1,
        question_type=QuestionType.NUMERIC,
        content=[ContentBlock(type="text", value="Tamaño de página en KiB si offset = 12 bits:")],
    )
    q3 = QuizQuestionRecord(
        question_id="q3",
        question_key="qk_33333333",
        question_index=2,
        question_type=QuestionType.SINGLE_CHOICE,
        content=[ContentBlock(type="text", value="Pregunta donde la IA se equivocó en Moodle")],
        options=[
            QuestionOption(
                id=0,
                option_key="opt_00000003",
                content=[ContentBlock(type="text", value="Opción A")],
            ),
            QuestionOption(
                id=1,
                option_key="opt_00000004",
                content=[ContentBlock(type="text", value="Opción B")],
            ),
        ],
    )
    q4 = QuizQuestionRecord(
        question_id="q4",
        question_key="qk_44444444",
        question_index=3,
        question_type=QuestionType.TEXT,
        content=[ContentBlock(type="text", value="Explica brevemente qué hace la TLB.")],
    )
    for q in (q1, q2, q3, q4):
        store.save_question(run_id, q)

    results = [
        QuizQuestionResultIn(
            question_id="q1",
            question_key="qk_11111111",
            question_index=0,
            question_type=QuestionType.SINGLE_CHOICE,
            is_visual=True,
            provider="openai",
            model="gpt-4o-mini",
            selected=[1],
            extraction_ms=10,
            inference_ms=50,
            submission_ms=10,
            total_ms=70,
            status=QuestionStatus.ANSWERED,
            correct=True,
            grading_source=GradingSource.MOODLE,
            grading_note="Correcto según revisión de Moodle.",
        ),
        QuizQuestionResultIn(
            question_id="q2",
            question_key="qk_22222222",
            question_index=1,
            question_type=QuestionType.NUMERIC,
            provider="openai",
            model="gpt-4o-mini",
            answer_text="4",
            extraction_ms=10,
            inference_ms=40,
            submission_ms=10,
            total_ms=60,
            status=QuestionStatus.ANSWERED,
            correct=None,
        ),
        QuizQuestionResultIn(
            question_id="q3",
            question_key="qk_33333333",
            question_index=2,
            question_type=QuestionType.SINGLE_CHOICE,
            provider="openai",
            model="gpt-4o-mini",
            selected=[0],
            extraction_ms=10,
            inference_ms=40,
            submission_ms=10,
            total_ms=60,
            status=QuestionStatus.ANSWERED,
            correct=False,
            grading_source=GradingSource.MOODLE,
            grading_note="La respuesta correcta era Opción B.",
        ),
        QuizQuestionResultIn(
            question_id="q4",
            question_key="qk_44444444",
            question_index=3,
            question_type=QuestionType.TEXT,
            provider="openai",
            model="gpt-4o-mini",
            answer_text="Caché de traducciones de direcciones virtuales a físicas.",
            extraction_ms=10,
            inference_ms=40,
            submission_ms=10,
            total_ms=60,
            status=QuestionStatus.ANSWERED,
            correct=None,
        ),
    ]
    for r in results:
        store.save_result(run_id, r)
    return ev_dir


def test_practice_hides_answers_grades_safely_and_saves_obsidian_note(tmp_path: Path) -> None:
    cfg_dir, data_dir, vault = tmp_path / "cfg", tmp_path / "data", tmp_path / "vault"
    vault.mkdir()
    _seed_quiz_run(data_dir)
    notes = NotesStore(cfg_dir, data_dir)
    notes.configure(vault)

    svc = QuizPracticeService(data_dir, notes_store=notes)
    listing = svc.list_worksheets()
    assert listing["pending_count"] == 1
    assert listing["completed_count"] == 0

    # Worksheet before submission MUST hide all reference answers & grading notes
    ws = svc.get_worksheet("run-practice-01")
    assert ws is not None
    raw_ws = json.dumps(ws)
    assert "Correcto según revisión de Moodle" not in raw_ws
    assert "La respuesta correcta era Opción B" not in raw_ws
    assert "reference_selected" not in raw_ws
    # Image is embedded inline from local MediaCache
    img_blocks = [b for b in ws["questions"][0]["content"] if b["type"] == "image"]
    assert img_blocks[0]["image_data_uri"].startswith("data:image/png;base64,")

    # Save partial draft -> status becomes in_progress (still counted as pending)
    draft_res = svc.save_draft("run-practice-01", {"q1": PracticeAnswer(selected=[1])})
    assert draft_res["draft_answered_count"] == 1
    assert svc.list_worksheets()["items"][0]["status"] == "in_progress"

    # Submit attempt: q1 right, q2 right (4,0 == 4), q3 matches wrong AI (must NOT be 'correct'!),
    # q4 open text with different phrasing -> self_review
    attempt = svc.submit_attempt(
        "run-practice-01",
        {
            "q1": PracticeAnswer(selected=[1]),
            "q2": PracticeAnswer(answer_text="4,0"),
            "q3": PracticeAnswer(selected=[0]),
            "q4": PracticeAnswer(answer_text="Guarda las páginas más usadas en caché"),
        },
        source="web",
    )
    by_qid = {i.question_id: i for i in attempt.items}
    assert by_qid["q1"].verdict == "correct"
    assert by_qid["q1"].reference_source == "official_correct"
    assert by_qid["q2"].verdict == "correct"
    assert by_qid["q2"].reference_source == "ai_pending"
    # Guardrail: matching a known-wrong AI answer must be flagged self_review, not correct
    assert by_qid["q3"].verdict == "self_review"
    assert by_qid["q3"].reference_source == "official_wrong_ai"
    assert by_qid["q4"].verdict == "self_review"
    assert attempt.correct_count == 2
    assert attempt.gradable_count == 2
    assert attempt.accuracy == 1.0

    # Completed now -> pending_count drops to 0 and Obsidian note was written
    after = svc.list_worksheets()
    assert after["pending_count"] == 0
    assert after["completed_count"] == 1
    assert attempt.obsidian_note_path is not None
    note_text = Path(attempt.obsidian_note_path).read_text(encoding="utf-8")
    assert "Práctica Quiz 42" in note_text
    assert "Preguntas a reforzar" in note_text

    # Offline HTML export contains questions and embedded image
    offline_html = svc.export_offline_html("run-practice-01")
    assert "Calificar y revisar" in offline_html
    assert "data:image/png;base64," in offline_html


async def test_dashboard_bridge_practice_endpoints_and_read_only_guard(tmp_path: Path) -> None:
    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    cfg_dir.mkdir(parents=True)
    _seed_quiz_run(data_dir)
    token = load_bridge_token(cfg_dir, create=True)
    origin = "https://ponki-dashboard.pages.dev"

    async def fake_agents(_paths: Any) -> dict[str, str | None]:
        return {"opencode": None}

    data = LocalAcademicData(cfg_dir, data_dir, check_agents=fake_agents)
    server = DashboardBridgeServer(
        data=data, token=token, port=0, allowed_origins=resolve_origins([origin])
    )
    port = await server.start()
    base = f"http://127.0.0.1:{port}"
    headers = {"Authorization": f"Bearer {token}", "Origin": origin}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # Read-only endpoints STILL reject POST with 405
            assert (await client.post(f"{base}/local/health", headers=headers)).status_code == 405

            # Health reports pending_practices == 1
            health = (await client.get(f"{base}/local/health", headers=headers)).json()
            assert health["pending_practices"] == 1

            # List & get worksheet
            listing = (await client.get(f"{base}/local/practice", headers=headers)).json()
            assert listing["pending_count"] == 1
            ws = (
                await client.get(f"{base}/local/practice/run-practice-01", headers=headers)
            ).json()
            assert ws["question_count"] == 4
            assert ws["attempts"] == []

            # Save partial draft via POST
            draft_resp = await client.post(
                f"{base}/local/practice/run-practice-01/draft",
                headers=headers,
                json={
                    "answers": {"q1": {"selected": [0], "answer_text": None, "answer_fields": {}}}
                },
            )
            assert draft_resp.status_code == 200
            assert draft_resp.json()["draft_answered_count"] == 1

            # Submit answers via POST -> graded & pending_practices becomes 0
            submit_resp = await client.post(
                f"{base}/local/practice/run-practice-01/submit",
                headers=headers,
                json={
                    "answers": {"q1": {"selected": [1], "answer_text": None, "answer_fields": {}}}
                },
            )
            assert submit_resp.status_code == 200
            body = submit_resp.json()
            assert body["attempt"]["correct_count"] == 1
            assert body["worksheet"]["status"] == "completed"

            health2 = (await client.get(f"{base}/local/health", headers=headers)).json()
            assert health2["pending_practices"] == 0

            # Reset draft keeps attempt history intact
            reset_resp = await client.post(
                f"{base}/local/practice/run-practice-01/reset", headers=headers, json={}
            )
            assert reset_resp.status_code == 200
            ws2 = (
                await client.get(f"{base}/local/practice/run-practice-01", headers=headers)
            ).json()
            assert len(ws2["attempts"]) == 1
    finally:
        await server.close()


def test_nightly_practice_reminder_repeats_each_evening_until_completed(tmp_path: Path) -> None:
    _seed_quiz_run(tmp_path)
    svc = QuizPracticeService(tmp_path)
    alert_state = AlertState()

    # 19:30 local -> not due yet
    before = datetime(2026, 12, 12, 19, 30, tzinfo=LOCAL).astimezone(UTC)
    assert practice_reminder_due(alert_state, before) is False

    # 20:05 local -> due!
    evening1 = datetime(2026, 12, 12, 20, 5, tzinfo=LOCAL).astimezone(UTC)
    assert practice_reminder_due(alert_state, evening1) is True
    msg = format_practice_reminder(svc.pending_worksheets(), html=True)
    assert "Quiz 42" in msg
    assert "/practicar 1" in msg
    assert "p:practica" in msg

    # Recorded for day 1 -> won't spam again the same night
    alert_state.practice_reminder_day = evening1.astimezone(LOCAL).date()
    assert practice_reminder_due(alert_state, evening1 + timedelta(hours=1)) is False

    # Next evening at 20:05 -> insists again because still pending!
    evening2 = datetime(2026, 12, 13, 20, 5, tzinfo=LOCAL).astimezone(UTC)
    assert practice_reminder_due(alert_state, evening2) is True

    # Once completed -> no pending worksheets left, stops insisting
    svc.submit_attempt("run-practice-01", {"q1": PracticeAnswer(selected=[1])}, source="web")
    assert svc.pending_worksheets() == []


async def test_telegram_practice_flow_sends_images_and_never_blocks_other_commands(
    tmp_path: Path,
) -> None:
    data_dir = tmp_path / "data"
    _seed_quiz_run(data_dir)
    SnapshotStore(data_dir).save(
        Snapshot(taken_at=datetime.now(UTC), courses=[Course(id=1, name="SO2")])
    )

    sent_docs: list[str] = []

    def handle_tg(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        if method == "sendDocument":
            match = re.search(rb'filename="([^"]+)"', request.content)
            assert match is not None
            sent_docs.append(match.group(1).decode())
        return httpx.Response(200, json={"ok": True, "result": True})

    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=OWNER_CHAT),
        transport=httpx.MockTransport(handle_tg),
    )
    svc = QuizPracticeService(data_dir)
    ctrl = QuizPracticeTelegramController(svc)

    async def fail_chat(_prompt: str) -> AgentOutput:
        raise AssertionError("chat AI must not be called for deterministic /practicar commands")

    bot = Bot(sender, BotStore(data_dir), SnapshotStore(data_dir), fail_chat, practice=ctrl)

    # List & start practice #1 -> sends Q1 image and hides answers
    listed = await bot.answer("/practicar", html=True)
    assert "Quiz 42" in listed
    started = await bot.answer("/practicar 1", html=True)
    assert "Pregunta 1 de 4" in started
    assert sent_docs == ["pregunta_1_1.png"]

    # Other commands still work normally while practice is active (NEVER blocks!)
    help_msg = await bot.answer("/ayuda", html=True)
    assert "Prácticas nocturnas" in help_msg

    # Answer Q1 (option 2 = Paginación), answer Q2 ("4"), skip Q3, finish
    r1 = await bot.answer("/responder 2", html=True)
    assert "Pregunta 2 de 4" in r1
    r2 = await bot.answer("/responder 4", html=True)
    assert "Pregunta 3 de 4" in r2
    r3 = await bot.answer("/saltar", html=True)
    assert "Pregunta 4 de 4" in r3
    done = await bot.answer("/finalizar", html=True)
    assert "Práctica completada" in done
    assert "2/2" in done
    assert svc.list_worksheets()["pending_count"] == 0


def test_cli_practice_commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(quiz_cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(quiz_cli, "err_console", Console(width=200, color_system=None, stderr=True))

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    _seed_quiz_run(data_dir)
    state = cli.CliState(store=CredentialStore(cfg_dir), data_dir=data_dir)
    runner = CliRunner()

    res_list = runner.invoke(cli.app, ["quiz", "practice", "list"], obj=state)
    assert res_list.exit_code == 0, res_list.output
    assert "run-practice" in res_list.output
    assert "pending" in res_list.output

    out_html = tmp_path / "practica.html"
    res_exp = runner.invoke(
        cli.app, ["quiz", "practice", "export", "run-practice", "-o", str(out_html)], obj=state
    )
    assert res_exp.exit_code == 0, res_exp.output
    assert out_html.is_file()
    assert "Calificar y revisar" in out_html.read_text(encoding="utf-8")

    res_hr = runner.invoke(cli.app, ["quiz", "practice", "reminder-hour", "21"], obj=state)
    assert res_hr.exit_code == 0, res_hr.output
    assert "21:00" in res_hr.output
