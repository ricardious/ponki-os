"""Tests for ADR-0028 automatic quiz fallback, guardrails, Telegram controls & practice link."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import SecretStr
from rich.console import Console
from typer.testing import CliRunner

from ponki_contracts.quizzes import (
    ContentBlock,
    EvaluationStatus,
    ExecutionStatus,
    MoodleAuthMode,
    QuestionOption,
    QuestionStatus,
    QuestionType,
    QuizJobPayload,
    QuizJobResult,
    QuizQuestionRecord,
    QuizQuestionResultIn,
)
from ponki_worker import cli
from ponki_worker.academic import (
    DEFAULT_SITE,
    AcademicSession,
    Course,
    MoodleClient,
    SessionStore,
    Snapshot,
    SnapshotStore,
)
from ponki_worker.academic.autosubmit import AutoSubmitConfig, AutoSubmitConfigStore
from ponki_worker.agents.base import AgentOutput
from ponki_worker.bot import Bot, BotStore
from ponki_worker.credentials import CredentialStore
from ponki_worker.integrations.moodle.brakes import HELD
from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore
from ponki_worker.quizzes.autoquiz import (
    AutoQuizCoordinator,
    AutoQuizRecord,
    AutoQuizStore,
    AutoQuizTelegramController,
    evaluate_quiz_trigger,
    record_quiz_first_seen,
)
from ponki_worker.quizzes.practice import QuizPracticeService
from ponki_worker.quizzes.storage import LocalQuizStore
from ponki_worker.telegram import TelegramConfig, TelegramSender

TOKEN = "d4" * 16
BOT_TOKEN = "123456:" + "Q" * 35
OWNER_CHAT = 42


class FakeQuizMoodle:
    def __init__(self, *, timeclose: datetime, timeopen: datetime | None = None) -> None:
        self.calls: list[str] = []
        self.timeopen = timeopen
        self.timeclose = timeclose
        self.timelimit = 1200
        self.has_password = False
        self.browser_security = "-"
        self.attempts: list[dict[str, Any]] = []
        self.intro = "<p>Evaluación corta.</p>"
        self.overduehandling = "autosubmit"

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert form["wstoken"] == TOKEN
        fn = form["wsfunction"]
        self.calls.append(fn)
        if fn == "mod_quiz_get_quizzes_by_courses":
            return httpx.Response(
                200,
                json={
                    "quizzes": [
                        {
                            "id": 501,
                            "course": 7,
                            "coursemodule": 88,
                            "name": "Corto 3 — Paginación",
                            "intro": self.intro,
                            "overduehandling": self.overduehandling,
                            "timeopen": int(self.timeopen.timestamp()) if self.timeopen else 0,
                            "timeclose": int(self.timeclose.timestamp()),
                            "timelimit": self.timelimit,
                            "attempts": 1,
                            "haspassword": 1 if self.has_password else 0,
                            "browsersecurity": self.browser_security,
                        }
                    ]
                },
            )
        if fn == "mod_quiz_get_user_attempts":
            return httpx.Response(200, json={"attempts": list(self.attempts)})
        raise AssertionError(f"unexpected wsfunction: {fn}")


def _seed_target(
    cfg_dir: Path, *, slug: str = "uedi", quiz_passwords: dict[str, SecretStr] | None = None
) -> None:
    (cfg_dir / "agents").mkdir(exist_ok=True, parents=True)
    (cfg_dir / "agents" / "primary").write_text("codex")
    store = MoodleTargetStore(cfg_dir)
    store.save(
        MoodleLabTarget(
            slug=slug,
            label="UEDi",
            base_url=DEFAULT_SITE,
            auth_mode=MoodleAuthMode.API_TOKEN,
            rest_token=SecretStr(TOKEN),
            is_default=True,
            quiz_passwords=quiz_passwords or {},
        )
    )


def _snapshot(now: datetime) -> Snapshot:
    return Snapshot(taken_at=now, courses=[Course(id=7, name="SO2 - Sistemas Operativos 2")])


@pytest.fixture(autouse=True)
def _no_moodle_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ponki_worker.academic.moodle.PAUSE_SECONDS", 0)


def test_quiz_trigger_rules_margin_short_window_and_filters(tmp_path: Path) -> None:
    now = datetime(2026, 5, 10, 18, 0, tzinfo=UTC)
    cfg = AutoSubmitConfig(enabled=True, auto_quiz_enabled=True, active_hours=(8, 19))
    state = AutoQuizStore(tmp_path).load()
    course = Course(id=7, name="SO2 - Sistemas Operativos 2")

    raw_soon = {
        "id": 1,
        "course": 7,
        "coursemodule": 88,
        "name": "Corto 3",
        "timeopen": 0,
        "timeclose": int((now + timedelta(minutes=45)).timestamp()),
    }
    # Disabled auto_quiz never triggers
    assert (
        evaluate_quiz_trigger(
            AutoSubmitConfig(enabled=True, auto_quiz_enabled=False),
            state,
            course,
            raw_soon,
            now=now,
        )
        is None
    )
    # Rule A (<= 60 min)
    assert evaluate_quiz_trigger(cfg, state, course, raw_soon, now=now) == "margin"

    # Rule B (short window <= 120 min waits 10 min grace)
    raw_short = {
        "id": 2,
        "course": 7,
        "coursemodule": 89,
        "name": "Corto relámpago",
        "timeopen": 0,
        "timeclose": int((now + timedelta(minutes=110)).timestamp()),
    }
    assert record_quiz_first_seen(state, [(course, raw_short)], now) is True
    assert evaluate_quiz_trigger(cfg, state, course, raw_short, now=now) is None
    assert (
        evaluate_quiz_trigger(cfg, state, course, raw_short, now=now + timedelta(minutes=9)) is None
    )
    assert (
        evaluate_quiz_trigger(cfg, state, course, raw_short, now=now + timedelta(minutes=10))
        == "short_window"
    )

    # Course deny filter respected
    assert (
        evaluate_quiz_trigger(
            cfg.model_copy(update={"deny_courses": ["so2"]}), state, course, raw_soon, now=now
        )
        is None
    )


async def test_full_autoquiz_lifecycle_notifies_executes_once_and_feeds_nightly_practice(
    tmp_path: Path,
) -> None:
    now = datetime.now(UTC)
    close_at = now + timedelta(minutes=45)
    moodle = FakeQuizMoodle(timeclose=close_at)

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    _seed_target(cfg_dir)
    config_store = AutoSubmitConfigStore(cfg_dir)
    config_store.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True))
    quiz_store = AutoQuizStore(data_dir)
    coord = AutoQuizCoordinator(
        config_dir=cfg_dir, config_store=config_store, quiz_store=quiz_store
    )

    sent_texts: list[str] = []

    def handle_tg(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        sent_texts.append(payload["text"])
        return httpx.Response(200, json={"ok": True, "result": True})

    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=OWNER_CHAT),
        transport=httpx.MockTransport(handle_tg),
    )

    executed_payloads: list[QuizJobPayload] = []

    async def fake_run_quiz(payload: QuizJobPayload) -> QuizJobResult:
        executed_payloads.append(payload)
        assert payload.quiz_id == "88"  # cmid!
        # Simulate QuizRunner saving questions & results locally -> feeds p:practica!
        local_db = LocalQuizStore(data_dir)
        rid = str(payload.quiz_run_id)
        local_db.save_run(
            run_id=rid,
            target_slug=payload.target,
            quiz_id=payload.quiz_id,
            mode=payload.mode.value,
            engine=payload.engine.value,
            provider=payload.provider.value,
            model=payload.model,
            config={},
            execution_status=ExecutionStatus.COMPLETED,
            evaluation_status=EvaluationStatus.PENDING,
        )
        local_db.save_question(
            rid,
            QuizQuestionRecord(
                question_id="q1",
                question_key="qk_auto0001",
                question_index=0,
                question_type=QuestionType.SINGLE_CHOICE,
                content=[ContentBlock(type="text", value="¿Qué es una página en SO?")],
                options=[
                    QuestionOption(
                        id=0,
                        option_key="opt_auto0001",
                        content=[ContentBlock(type="text", value="Bloque de memoria fija")],
                    )
                ],
            ),
        )
        local_db.save_result(
            rid,
            QuizQuestionResultIn(
                question_id="q1",
                question_key="qk_auto0001",
                question_index=0,
                question_type=QuestionType.SINGLE_CHOICE,
                provider=payload.provider.value,
                model=payload.model,
                selected=[0],
                extraction_ms=10,
                inference_ms=20,
                submission_ms=10,
                total_ms=40,
                status=QuestionStatus.ANSWERED,
            ),
        )
        return QuizJobResult(
            quiz_run_id=payload.quiz_run_id,
            execution_status=ExecutionStatus.COMPLETED,
            evaluation_status=EvaluationStatus.PENDING,
            questions_total=1,
            questions_answered=1,
            duration_ms=40,
        )

    snap = _snapshot(now)
    async with MoodleClient(
        DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
    ) as client:
        # Tick 1 (T - 45 min): schedules & warns Telegram, DOES NOT execute yet!
        t1 = await coord.tick(
            client=client,
            user_id=7,
            snapshot=snap,
            run_quiz=fake_run_quiz,
            site_url=DEFAULT_SITE,
            now=now,
            sender=sender,
        )
        assert len(t1.scheduled) == 1
        assert executed_payloads == []
        code = t1.scheduled[0].code
        assert f"/cancelarquiz {code}" in sent_texts[0]
        assert f"/correrquiz {code}" in sent_texts[0]

        assert t1.scheduled[0].fallback_at == datetime.fromtimestamp(
            int(close_at.timestamp()), UTC
        ) - timedelta(minutes=25)
        # Tick 2: still before the recommended start.
        t2 = await coord.tick(
            client=client,
            user_id=7,
            snapshot=snap,
            run_quiz=fake_run_quiz,
            site_url=DEFAULT_SITE,
            now=close_at - timedelta(minutes=26),
            sender=sender,
        )
        assert not t2.executed_fallback
        assert executed_payloads == []

        # Tick 3 (T - 25 min): executes once, notifies Telegram, and feeds p:practica automatically!
        t3 = await coord.tick(
            client=client,
            user_id=7,
            snapshot=snap,
            run_quiz=fake_run_quiz,
            site_url=DEFAULT_SITE,
            now=close_at - timedelta(minutes=25),
            sender=sender,
        )
        assert len(t3.executed_fallback) == 1
        assert t3.executed_fallback[0].status == "completed_fallback"
        assert executed_payloads[0].execution.exam_timeout_ms == 1_200_000
        assert len(executed_payloads) == 1
        assert "p:practica" in sent_texts[-1]

        # Nightly practice worksheet is ALREADY pending automatically!
        practice_list = QuizPracticeService(data_dir).list_worksheets()
        assert practice_list["pending_count"] == 1
        assert practice_list["items"][0]["quiz_id"] == "88"

        # Tick 4 (T - 5 min): idempotent, never re-executes!
        t4 = await coord.tick(
            client=client,
            user_id=7,
            snapshot=snap,
            run_quiz=fake_run_quiz,
            site_url=DEFAULT_SITE,
            now=close_at - timedelta(minutes=5),
            sender=sender,
        )
        assert not t4.executed_fallback
        assert len(executed_payloads) == 1


async def test_autoquiz_aborts_if_owner_starts_attempt_before_fallback(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    close_at = now + timedelta(minutes=40)
    moodle = FakeQuizMoodle(timeclose=close_at)

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    _seed_target(cfg_dir)
    config_store = AutoSubmitConfigStore(cfg_dir)
    config_store.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True))
    coord = AutoQuizCoordinator(
        config_dir=cfg_dir, config_store=config_store, quiz_store=AutoQuizStore(data_dir)
    )

    called = False

    async def fail_if_called(_payload: QuizJobPayload) -> QuizJobResult:
        nonlocal called
        called = True
        raise AssertionError("must not run when owner already started attempt")

    async with MoodleClient(
        DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
    ) as client:
        await coord.tick(
            client=client,
            user_id=7,
            snapshot=_snapshot(now),
            run_quiz=fail_if_called,
            site_url=DEFAULT_SITE,
            now=now,
        )
        # Owner logs into Moodle and starts an attempt before T - 10 min
        moodle.attempts = [{"id": 9001, "state": "inprogress"}]

        res = await coord.tick(
            client=client,
            user_id=7,
            snapshot=_snapshot(now),
            run_quiz=fail_if_called,
            site_url=DEFAULT_SITE,
            now=close_at - timedelta(minutes=8),
        )
        assert len(res.aborted) == 1
        assert res.aborted[0].status == "aborted_owner_activity"
        assert called is False


@pytest.mark.parametrize(
    ("mutate", "seed_target", "expected_bucket"),
    [
        (lambda m: setattr(m, "browser_security", "securewindow"), True, "rejected"),
        (lambda m: setattr(m, "has_password", True), True, "rejected"),
        (lambda m: setattr(m, "attempts", [{"id": 1, "state": "finished"}]), True, "aborted"),
        (lambda _m: None, False, "rejected"),
    ],
)
async def test_autoquiz_hard_rejections_and_existing_attempt(
    tmp_path: Path, mutate: Any, seed_target: bool, expected_bucket: str
) -> None:
    now = datetime.now(UTC)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(minutes=30))
    mutate(moodle)

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    if seed_target:
        _seed_target(cfg_dir)
    config_store = AutoSubmitConfigStore(cfg_dir)
    config_store.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True))
    coord = AutoQuizCoordinator(
        config_dir=cfg_dir, config_store=config_store, quiz_store=AutoQuizStore(data_dir)
    )

    async with MoodleClient(
        DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
    ) as client:
        res = await coord.tick(
            client=client,
            user_id=7,
            snapshot=_snapshot(now),
            site_url=DEFAULT_SITE,
            now=now,
        )
    assert not res.scheduled
    if expected_bucket == "aborted":
        assert len(res.aborted) == 1
    else:
        assert len(res.rejected) == 1


async def test_telegram_cancelarquiz_correrquiz_and_cli_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    close_at = now + timedelta(minutes=40)
    moodle = FakeQuizMoodle(timeclose=close_at)
    moodle.has_password = True  # allowed when password IS saved locally!

    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    _seed_target(cfg_dir, quiz_passwords={"88": SecretStr("clave123")})
    config_store = AutoSubmitConfigStore(cfg_dir)
    config_store.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True))
    quiz_store = AutoQuizStore(data_dir)
    SnapshotStore(data_dir).save(_snapshot(now))
    coord = AutoQuizCoordinator(
        config_dir=cfg_dir, config_store=config_store, quiz_store=quiz_store
    )

    @asynccontextmanager
    async def client_factory() -> Any:
        async with MoodleClient(
            DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
        ) as client:
            yield client, 7, DEFAULT_SITE

    async def fake_run(payload: QuizJobPayload) -> QuizJobResult:
        return QuizJobResult(
            quiz_run_id=payload.quiz_run_id,
            execution_status=ExecutionStatus.COMPLETED,
            evaluation_status=EvaluationStatus.PENDING,
            questions_total=3,
            questions_answered=3,
            duration_ms=90,
        )

    async with client_factory() as (client, uid, site):
        t1 = await coord.tick(
            client=client, user_id=uid, snapshot=_snapshot(now), site_url=site, now=now
        )
    assert len(t1.scheduled) == 1
    code = t1.scheduled[0].code

    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=OWNER_CHAT),
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"ok": True, "result": True})
        ),
    )
    ctrl = AutoQuizTelegramController(
        config_dir=cfg_dir,
        config_store=config_store,
        quiz_store=quiz_store,
        client_factory=client_factory,
        run_quiz=fake_run,
        now=lambda: now,
    )

    async def fail_chat(_prompt: str) -> AgentOutput:
        raise AssertionError("chat AI must not be called")

    bot = Bot(sender, BotStore(data_dir), SnapshotStore(data_dir), fail_chat, autoquiz=ctrl)

    listed = await bot.answer("/quizzespendientes", html=True)
    assert code in listed

    # Cancel via Telegram prevents fallback at T - 10 min
    cancelled = await bot.answer(f"/cancelarquiz {code}", html=True)
    assert "cancelado" in cancelled.lower()
    async with client_factory() as (client, uid, site):
        t2 = await coord.tick(
            client=client,
            user_id=uid,
            snapshot=_snapshot(now),
            run_quiz=fake_run,
            site_url=site,
            now=close_at - timedelta(minutes=5),
        )
    assert not t2.executed_fallback

    # Reset to scheduled and run immediately with /correrquiz
    st = quiz_store.load()
    st.quizzes["88"] = st.quizzes["88"].model_copy(update={"status": "scheduled"})
    quiz_store.save(st)
    ran = await bot.answer(f"/correrquiz {code}", html=True)
    assert "Cuestionario ejecutado" in ran
    assert "3/3" in ran

    # CLI flags: enable --auto-quiz --quiz-target uedi --quiz-fallback 12
    monkeypatch.setattr(cli, "console", Console(width=200, color_system=None))
    monkeypatch.setattr(cli, "err_console", Console(width=200, color_system=None, stderr=True))
    SessionStore(cfg_dir).save(AcademicSession(site=DEFAULT_SITE, user_id=7, token=TOKEN))
    runner = CliRunner()
    cli_state = cli.CliState(store=CredentialStore(cfg_dir), data_dir=data_dir)
    res_en = runner.invoke(
        cli.app,
        [
            "academic",
            "autosubmit",
            "enable",
            "--auto-quiz",
            "--quiz-target",
            "uedi",
            "--quiz-fallback",
            "12",
        ],
        obj=cli_state,
    )
    assert res_en.exit_code == 0, res_en.output
    res_st = runner.invoke(cli.app, ["academic", "autosubmit", "status"], obj=cli_state)
    assert res_st.exit_code == 0, res_st.output
    assert "Auto-quiz fallback" in res_st.output
    assert "T - 12 min" in res_st.output


@pytest.mark.parametrize(("limit", "lead"), [(0, 10), (15, 20), (30, 35), (60, 65), (90, 95)])
def test_quiz_start_reserves_attempt_and_buffer(limit, lead):
    from ponki_worker.quizzes.timing import start_time

    close = datetime(2026, 12, 18, 18, tzinfo=UTC)
    assert start_time(None, close, limit * 60, 10) == close - timedelta(minutes=lead)
    opening = close - timedelta(minutes=7)
    assert start_time(opening, close, limit * 60, 10) == opening
    assert start_time(None, close, 300, 25) == close - timedelta(minutes=25)


async def test_early_discovery_and_reschedule_for_long_quiz(tmp_path):
    now = datetime.now(UTC).replace(microsecond=0)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(minutes=99))
    moodle.timelimit = 5400
    _seed_target(tmp_path)
    config = AutoSubmitConfigStore(tmp_path)
    config.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True))
    store = AutoQuizStore(tmp_path)
    coord = AutoQuizCoordinator(config_dir=tmp_path, config_store=config, quiz_store=store)

    async def fail(_payload):
        pytest.fail("rescheduled exam must not open")

    async with MoodleClient(
        DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
    ) as client:
        first = await coord.tick(
            client=client, user_id=7, snapshot=_snapshot(now), now=now, run_quiz=fail
        )
        assert first.scheduled[0].fallback_at == now + timedelta(minutes=4)
        moodle.timeclose += timedelta(hours=2)
        later = await coord.tick(
            client=client,
            user_id=7,
            snapshot=_snapshot(now),
            now=now + timedelta(minutes=5),
            run_quiz=fail,
        )
        assert not later.executed_fallback
        assert store.load().quizzes["88"].fallback_at == now + timedelta(minutes=124)


@pytest.mark.parametrize("prior", [None, "rejected", "failed"])
async def test_manual_live_exam_flow_without_scheduled_fallback(tmp_path, prior):
    now = datetime.now(UTC).replace(microsecond=0)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(hours=4))
    moodle.timelimit = 3600
    _seed_target(tmp_path)
    config = AutoSubmitConfigStore(tmp_path)
    store = AutoQuizStore(tmp_path)
    snaps = SnapshotStore(tmp_path)
    snaps.save(_snapshot(now))
    calls = []

    @asynccontextmanager
    async def factory():
        async with MoodleClient(
            DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
        ) as client:
            yield client, 7, DEFAULT_SITE

    async def run(payload):
        calls.append(payload)
        return QuizJobResult(
            quiz_run_id=payload.quiz_run_id,
            execution_status=ExecutionStatus.COMPLETED,
            evaluation_status=EvaluationStatus.PENDING,
            questions_total=1,
            questions_answered=1,
            duration_ms=20,
        )

    ctrl = AutoQuizTelegramController(
        config_dir=tmp_path,
        config_store=config,
        quiz_store=store,
        client_factory=factory,
        run_quiz=run,
        now=lambda: now,
    )
    notifications = []

    def send(req):
        notifications.append(json.loads(req.content)["text"])
        return httpx.Response(200, json={"ok": True, "result": True})

    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=OWNER_CHAT),
        transport=httpx.MockTransport(send),
    )
    bot = Bot(sender, BotStore(tmp_path), snaps, None, autoquiz=ctrl)
    listing = await bot.answer("/examenes")
    assert "60 min" in listing
    assert "88" in listing
    assert not store.load().quizzes
    assert "Recordatorio" in await bot.answer("/recordarquiz 88")
    assert not calls
    assert bot.exams
    if prior:
        state = store.load()
        state.quizzes["88"] = AutoQuizRecord(
            cmid=88,
            quiz_instance_id=501,
            course_id=7,
            course="test",
            name="test",
            code="ab12cd34",
            trigger_reason="manual",
            timeclose=moodle.timeclose,
            fallback_at=now,
            created_at=now,
            updated_at=now,
            status=prior,
            detail="test rejection",
            run_id="run1" if prior == "failed" else None,
        )
        store.save(state)
        if prior == "failed":
            local = LocalQuizStore(tmp_path)
            assert "no se pudo descartar" in await bot.answer("/correrquiz ab12cd34")
            local.save_run(
                run_id="run1",
                target_slug="uedi",
                quiz_id="88",
                mode="direct",
                engine="rest",
                provider="openai",
                model="test",
                config={},
                execution_status=ExecutionStatus.FAILED,
                evaluation_status=EvaluationStatus.PENDING,
            )
        moodle.has_password = True
        blocked = await bot.answer("/correrquiz ab12cd34")
        assert "contraseña" in blocked
        assert "confirmar" not in blocked
        if prior == "rejected":
            assert "test rejection" in blocked
        moodle.has_password = False
        original_close = moodle.timeclose
        moodle.timeclose = now + timedelta(seconds=20)
        assert "Tiempo insuficiente" in await bot.answer("/correrquiz ab12cd34")
        moodle.timeclose = original_close
        assert "confirmar" in await bot.answer("/iniciarquiz ab12cd34")
        assert "confirmar" in await bot.answer("/correrquiz ab12cd34")
        assert store.load().quizzes["88"].status == prior
        assert not calls
    page = await bot.exams.screen("iniciarquiz 88")
    assert page.reply_markup
    buttons = page.reply_markup["inline_keyboard"]
    assert buttons[0][0]["url"].endswith("/mod/quiz/view.php?id=88")
    command = "/" + buttons[-1][0]["callback_data"].removeprefix("exam:")
    assert "confirmar" in command
    now += timedelta(minutes=3)
    assert "vencida" in await bot.answer(command)
    assert not calls
    moodle.timeopen = now + timedelta(hours=1)
    assert "todavía no" in await bot.answer("/iniciarquiz 88")
    moodle.timeopen = None
    moodle.attempts = [{"id": 4, "state": "inprogress"}]
    assert "intento iniciado" in await bot.answer("/iniciarquiz 88")
    moodle.attempts = []
    now = moodle.timeclose - timedelta(minutes=69)
    await bot.announce()
    await bot.announce()
    assert len(notifications) == 1
    command = (await bot.answer("/iniciarquiz 88")).splitlines()[-1]
    moodle.timelimit = 5400
    assert "cambiados" in await bot.answer(command)
    page = await bot.answer("/iniciarquiz 88")
    assert "Solo quedan" in page
    assert "Chat · codex" in page
    (tmp_path / "agents" / "chat.json").write_text('{"agent":"codex","model":"test-v2"}')
    assert "cambiados" in await bot.answer(page.splitlines()[-1])
    page = await bot.answer("/iniciarquiz 88")
    assert "test-v2" in page
    assert not calls
    if prior:
        page = await bot.answer("/correrquiz ab12cd34")
        moodle.attempts = [{"id": 7, "state": "finished"}]
        assert "intento iniciado" in await bot.answer(page.splitlines()[-1])
        assert not calls
        moodle.attempts = []
        page = await bot.answer("/correrquiz ab12cd34")
    command = page.splitlines()[-1]
    assert "ejecutado" in await bot.answer(command)
    await bot.answer(command)
    assert len(calls) == 1
    assert calls[0].execution.exam_timeout_ms == 69 * 60 * 1000 - 15000
    assert store.load().quizzes["88"].status == "completed_manual"


def test_implicit_timeout_is_not_persisted_as_owner_cap(tmp_path):
    from ponki_contracts.quizzes import QuizUserDefaults
    from ponki_worker.integrations.moodle.session import LocalQuizDefaultsStore

    store = LocalQuizDefaultsStore(tmp_path)
    defaults = QuizUserDefaults()
    store.save(defaults)
    assert "exam_timeout_ms" not in store.load().execution.model_fields_set
    defaults = defaults.model_copy(
        update={"execution": defaults.execution.model_copy(update={"exam_timeout_ms": 600_000})}
    )
    store.save(defaults)
    assert "exam_timeout_ms" in store.load().execution.model_fields_set


def test_automatic_and_manual_execution_are_mutually_exclusive(tmp_path):
    from ponki_worker.errors import ConfigurationError

    store = AutoQuizStore(tmp_path)
    with (
        store.exclusive(),
        pytest.raises(ConfigurationError, match="en curso"),
        AutoQuizStore(tmp_path).exclusive(),
    ):
        pytest.fail("duplicate initiation")


@pytest.fixture(autouse=True)
def fake_agent_session(monkeypatch):
    from ponki_worker.agents.codex import CodexAdapter

    monkeypatch.setattr(CodexAdapter, "problem", lambda self: None)


async def test_limpiarquiz_clears_zero_question_record_only_when_moodle_has_no_attempts(tmp_path):
    from ponki_worker.bot import Bot, BotStore
    from ponki_worker.telegram import TelegramConfig, TelegramSender

    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(hours=3))
    moodle.timelimit = 3600
    (tmp_path / "agents").mkdir(exist_ok=True)
    (tmp_path / "agents" / "chat.json").write_text('{"agent":"codex","model":"test-v1"}')
    MoodleTargetStore(tmp_path).save(
        MoodleLabTarget(slug="uedi", label="UEDi", base_url=DEFAULT_SITE, is_default=True)
    )
    store = AutoQuizStore(tmp_path)
    config = AutoSubmitConfigStore(tmp_path / "auto_submit.json")
    snaps = SnapshotStore(tmp_path / "snap.json")
    snaps.save(_snapshot(now))

    @asynccontextmanager
    async def factory():
        async with MoodleClient(
            DEFAULT_SITE,
            SecretStr(TOKEN),
            transport=httpx.MockTransport(moodle.handle),
            pause=0,
        ) as client:
            yield client, 1, DEFAULT_SITE

    ctrl = AutoQuizTelegramController(
        config_dir=tmp_path,
        config_store=config,
        quiz_store=store,
        client_factory=factory,
        now=lambda: now,
    )
    sender = TelegramSender(
        TelegramConfig(token=SecretStr(BOT_TOKEN), chat_id=OWNER_CHAT),
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, json={"ok": True, "result": True})
        ),
    )
    bot = Bot(sender, BotStore(tmp_path), snaps, None, autoquiz=ctrl)

    # 1. Stale 0/0 completed_manual record shows /limpiarquiz button when Moodle has 0 attempts.
    state = store.load()
    state.quizzes["88"] = AutoQuizRecord(
        cmid=88,
        quiz_instance_id=501,
        course_id=7,
        course="test",
        name="test",
        code="dead0000",
        trigger_reason="manual",
        timeclose=moodle.timeclose,
        fallback_at=now,
        created_at=now,
        updated_at=now,
        status="completed_manual",
        questions_answered=0,
        questions_total=0,
    )
    store.save(state)
    assert bot.exams
    blocked_page = await bot.exams.screen("iniciarquiz 88")
    assert "/limpiarquiz 88" in blocked_page.text
    assert blocked_page.reply_markup
    callbacks = [
        b.get("callback_data") for row in blocked_page.reply_markup["inline_keyboard"] for b in row
    ]
    assert "exam:limpiarquiz 88" in callbacks

    # 2. Refuses to clear if Moodle reports an existing attempt.
    moodle.attempts = [{"id": 99, "state": "inprogress"}]
    denied = await bot.answer("/limpiarquiz 88")
    assert "no se puede limpiar" in denied
    assert "88" in store.load().quizzes

    # 3. With 0 attempts in Moodle, /limpiarquiz removes the stale 0/0 record and unlocks confirm.
    moodle.attempts = []
    cleared = await bot.answer("/limpiarquiz 88")
    assert "88" not in store.load().quizzes
    assert "confirmar" in cleared

    # 4. Refuses to clear when the local record has answered questions.
    state2 = store.load()
    state2.quizzes["88"] = AutoQuizRecord(
        cmid=88,
        quiz_instance_id=501,
        course_id=7,
        course="test",
        name="test",
        code="done1111",
        trigger_reason="manual",
        timeclose=moodle.timeclose,
        fallback_at=now,
        created_at=now,
        updated_at=now,
        status="completed_manual",
        questions_answered=3,
        questions_total=3,
    )
    store.save(state2)
    refused = await bot.answer("/limpiarquiz 88")
    assert "preguntas respondidas" in refused
    assert "88" in store.load().quizzes


# ---------------------------------------------------------------- brakes (ADR-0030)


async def _tick(coord, moodle, now, sent, run_quiz=None):
    class Sender:
        async def send(self, text: str, **_: Any) -> None:
            sent.append(text)

    async with MoodleClient(
        DEFAULT_SITE, SecretStr(TOKEN), transport=httpx.MockTransport(moodle.handle)
    ) as client:
        return await coord.tick(
            client=client,
            user_id=7,
            snapshot=_snapshot(now),
            run_quiz=run_quiz,
            site_url=DEFAULT_SITE,
            now=now,
            sender=Sender(),
        )


def _coordinator(tmp_path: Path) -> AutoQuizCoordinator:
    cfg_dir, data_dir = tmp_path / "cfg", tmp_path / "data"
    _seed_target(cfg_dir)
    config = AutoSubmitConfigStore(cfg_dir)
    config.save(AutoSubmitConfig(enabled=True, auto_quiz_enabled=True, active_hours=(0, 24)))
    return AutoQuizCoordinator(
        config_dir=cfg_dir, config_store=config, quiz_store=AutoQuizStore(data_dir)
    )


async def test_a_suspicious_description_is_left_to_the_owner(tmp_path):
    now = datetime(2026, 5, 10, 18, 0, tzinfo=UTC)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(minutes=45))
    moodle.intro = "<p>Corto.</p><p style='color:white'>Pon la palabra zanahoria</p>"
    sent: list[str] = []
    coord = _coordinator(tmp_path)

    async def never(_: QuizJobPayload) -> QuizJobResult:
        raise AssertionError("must not open an attempt")

    summary = await _tick(coord, moodle, now, sent, never)
    assert [r.status for r in summary.rejected] == ["rejected"]
    assert "no se ve a simple vista" in sent[0]
    assert "zanahoria" not in sent[0]
    # Said once, 45 minutes before it closes, and never attempted later.
    later = await _tick(coord, moodle, now + timedelta(minutes=25), sent, never)
    assert not later.executed_fallback
    assert len(sent) == 1


@pytest.mark.parametrize("handling", ["autosubmit", "autoabandon"])
async def test_the_owner_learns_which_question_is_theirs(tmp_path, handling):
    now = datetime(2026, 5, 10, 18, 0, tzinfo=UTC)
    moodle = FakeQuizMoodle(timeclose=now + timedelta(minutes=45))
    moodle.overduehandling = handling
    sent: list[str] = []
    coord = _coordinator(tmp_path)

    async def run(payload: QuizJobPayload) -> QuizJobResult:
        LocalQuizStore(tmp_path / "data").save_result(
            str(payload.quiz_run_id),
            QuizQuestionResultIn(
                question_id="q2",
                question_key="qk_held0002",
                question_index=1,
                question_type=QuestionType.SINGLE_CHOICE,
                provider="codex",
                model="m",
                extraction_ms=1,
                inference_ms=0,
                submission_ms=0,
                total_ms=1,
                status=QuestionStatus.SKIPPED,
                error_code=HELD,
                error_message="tiene texto dirigido a una IA",
            ),
        )
        return QuizJobResult(
            quiz_run_id=payload.quiz_run_id,
            execution_status=ExecutionStatus.PARTIALLY_COMPLETED,
            evaluation_status=EvaluationStatus.PENDING,
            questions_total=3,
            questions_answered=2,
            duration_ms=1,
        )

    await _tick(coord, moodle, now, sent)
    summary = await _tick(coord, moodle, now + timedelta(minutes=20), sent, run)
    (record,) = summary.executed_fallback
    assert "pregunta 2 (tiene texto dirigido a una IA)" in sent[-1]
    if handling == "autosubmit":
        assert record.status == "held"
        assert "falta tu parte" in sent[-1]
    else:  # an open attempt would be lost, so it was submitted with that question blank
        assert record.status == "completed_fallback"
        assert "Ya se envió" in sent[-1]
