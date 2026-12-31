"""Tests for Telegram quiz integration: commands, NL, inline buttons, exports & CLI."""

import json
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr
from typer.testing import CliRunner

from ponki_contracts.quizzes import (
    AIProviderName,
    EvaluationStatus,
    ExecutionStatus,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuestionStatus,
    QuestionType,
    QuizCompareResponse,
    QuizComparisonRow,
    QuizCreateRequest,
    QuizEngine,
    QuizExecutionConfig,
    QuizMetricsSummary,
    QuizMode,
    QuizQuestionRecord,
    QuizQuestionResultView,
    QuizResultsResponse,
    QuizRunView,
    QuizSyncGradesResponse,
    QuizTargetView,
    QuizUserDefaults,
)
from ponki_worker.academic.sync import SnapshotStore
from ponki_worker.agents.base import AgentOutput
from ponki_worker.bot import Bot, BotStore
from ponki_worker.cli import CliState, app
from ponki_worker.credentials import CredentialStore
from ponki_worker.quizzes.telegram_control import (
    QuizApiBridge,
    QuizNotificationInbox,
    QuizTelegramController,
    parse_natural_quiz_request,
)
from ponki_worker.telegram import TelegramConfig, TelegramSender

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return _ANSI.sub("", text)


def _make_run(
    run_id: UUID, *, eval_status: EvaluationStatus = EvaluationStatus.UNAVAILABLE
) -> QuizRunView:
    now = datetime.now(UTC)
    return QuizRunView(
        id=run_id,
        job_id=uuid4(),
        target_id=uuid4(),
        target_slug="moodle-lab",
        quiz_id="42",
        mode=QuizMode.MCP,
        engine=QuizEngine.PERSISTENT_BROWSER,
        provider="openai",
        model="gpt-4o-mini",
        config={},
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=eval_status,
        metrics=QuizMetricsSummary(
            total_questions=1,
            answered=1,
            graded_questions=0 if eval_status is EvaluationStatus.UNAVAILABLE else 1,
            pending_grading_questions=1 if eval_status is EvaluationStatus.UNAVAILABLE else 0,
            accuracy=None if eval_status is EvaluationStatus.UNAVAILABLE else 1.0,
            p50_ms=120.0,
        ),
        created_at=now,
        updated_at=now,
    )


def test_natural_language_parser():
    parsed = parse_natural_quiz_request(
        "Corre el cuestionario 42 en moodle-lab con openai gpt-4o "
        "modo mcp timeout 10s examen 300s sin imagenes"
    )
    assert parsed is not None
    assert parsed["intent"] == "create"
    assert parsed["target"] == "moodle-lab"
    assert parsed["quiz_id"] == "42"
    assert parsed["mode"] == "mcp"
    assert parsed["provider"] == "openai"
    assert parsed["question_timeout_ms"] == 10_000
    assert parsed["exam_timeout_ms"] == 300_000
    assert parsed["multimodal_enabled"] is False


async def test_telegram_bot_quiz_commands_callbacks_exports_and_notifications(tmp_path):
    now = datetime.now(UTC)
    run_id = uuid4()
    runs: dict[UUID, QuizRunView] = {run_id: _make_run(run_id)}
    created_requests: list[QuizCreateRequest] = []
    synced_ids: list[UUID] = []

    target_view = QuizTargetView(
        id=uuid4(),
        slug="moodle-lab",
        label="Lab",
        base_url="https://lab.example.edu",
        allowed_hosts=["lab.example.edu"],
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
        enabled=True,
        created_at=now,
        updated_at=now,
    )

    async def list_targets():
        return [target_view]

    async def create_quiz(req: QuizCreateRequest):
        created_requests.append(req)
        new_id = uuid4()
        view = _make_run(new_id)
        runs[new_id] = view
        return view

    async def list_quizzes():
        return list(runs.values())

    async def get_quiz(rid: UUID):
        return runs[rid]

    async def cancel_quiz(rid: UUID, reason: str | None):
        r = runs[rid].model_copy(update={"execution_status": ExecutionStatus.CANCELLED})
        runs[rid] = r
        return r

    async def get_results(rid: UUID):
        r = runs[rid]
        return QuizResultsResponse(
            run=r,
            questions=[
                QuizQuestionRecord(
                    question_id="q1",
                    question_key="qk_12345678",
                    question_index=0,
                    question_type=QuestionType.SINGLE_CHOICE,
                    content=[{"type": "text", "value": "Q1"}],
                )
            ],
            results=[
                QuizQuestionResultView(
                    id=uuid4(),
                    run_id=rid,
                    question_id="q1",
                    question_key="qk_12345678",
                    question_index=0,
                    question_type=QuestionType.SINGLE_CHOICE,
                    is_visual=False,
                    provider="openai",
                    model="gpt-4o-mini",
                    extraction_ms=10.0,
                    inference_ms=100.0,
                    submission_ms=10.0,
                    total_ms=120.0,
                    status=QuestionStatus.ANSWERED,
                    correct=None,
                )
            ],
        )

    async def compare(quiz_id: str | None):
        r = runs[run_id]
        return QuizCompareResponse(
            items=[
                QuizComparisonRow(
                    run_id=r.id,
                    target_slug=r.target_slug,
                    quiz_id=r.quiz_id,
                    mode=r.mode,
                    provider=r.provider,
                    model=r.model,
                    execution_status=r.execution_status,
                    evaluation_status=r.evaluation_status,
                    created_at=now,
                )
            ]
        )

    async def sync_grades(rid: UUID):
        synced_ids.append(rid)
        return QuizSyncGradesResponse(run_id=rid, job_id=uuid4(), status="QUEUED")

    sent_calls: list[tuple[str, Any]] = []
    owner_id = 777001
    updates_queue: list[dict[str, Any]] = [
        # Stranger callback MUST be ignored
        {
            "update_id": 1,
            "callback_query": {
                "id": "cb-stranger",
                "from": {"id": 999999, "is_bot": False},
                "message": {"chat": {"id": 999999, "type": "private"}},
                "data": "quiz:new",
            },
        },
        # Owner command: /quiz
        {
            "update_id": 2,
            "message": {
                "date": int(now.timestamp()),
                "chat": {"id": owner_id, "type": "private"},
                "from": {"id": owner_id, "is_bot": False},
                "text": "/quiz",
            },
        },
        # Owner natural language quiz creation
        {
            "update_id": 3,
            "message": {
                "date": int(now.timestamp()),
                "chat": {"id": owner_id, "type": "private"},
                "from": {"id": owner_id, "is_bot": False},
                "text": (
                    "Ejecuta el quiz 42 en moodle-lab con openai gpt-4o-mini modo mcp timeout 10s"
                ),
            },
        },
        # Owner inline callback: export CSV
        {
            "update_id": 4,
            "callback_query": {
                "id": "cb-csv",
                "from": {"id": owner_id, "is_bot": False},
                "message": {"chat": {"id": owner_id, "type": "private"}},
                "data": f"quiz:expc:{str(run_id)[:8]}",
            },
        },
        # Owner inline callback: sync deferred grades
        {
            "update_id": 5,
            "callback_query": {
                "id": "cb-sync",
                "from": {"id": owner_id, "is_bot": False},
                "message": {"chat": {"id": owner_id, "type": "private"}},
                "data": f"quiz:sync:{str(run_id)[:8]}",
            },
        },
    ]

    def tg_handler(request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "getUpdates":
            body = json.loads(request.content)
            assert body["allowed_updates"] == ["message", "callback_query"]
            batch = list(updates_queue)
            updates_queue.clear()
            return httpx.Response(200, json={"ok": True, "result": batch})
        if method == "sendDocument":
            sent_calls.append(("sendDocument", request.content.decode("utf-8", errors="ignore")))
            return httpx.Response(200, json={"ok": True, "result": {}})
        body = json.loads(request.content)
        sent_calls.append((method, body))
        return httpx.Response(200, json={"ok": True, "result": {}})

    inbox = QuizNotificationInbox(tmp_path / "data")
    # Enqueue independent notifications: execution_finished + evaluation_completed
    inbox.push(
        "execution_finished",
        {
            "run_id": str(run_id),
            "target": "moodle-lab",
            "quiz_id": "42",
            "mode": "mcp",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "execution_status": "completed",
            "evaluation_status": "unavailable",
            "metrics": {"answered": 1, "total_questions": 1, "p50_ms": 120.0},
        },
    )
    inbox.push(
        "evaluation_completed",
        {
            "run_id": str(run_id),
            "target": "moodle-lab",
            "quiz_id": "42",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "evaluation_status": "graded",
            "metrics": {
                "accuracy": 1.0,
                "total_score": 1.0,
                "max_score": 1.0,
                "graded_questions": 1,
            },
        },
    )

    sender = TelegramSender(
        TelegramConfig(token=SecretStr("123:test-bot-token"), chat_id=owner_id),
        transport=httpx.MockTransport(tg_handler),
    )
    ctrl = QuizTelegramController(
        QuizApiBridge(
            list_targets=list_targets,
            create_quiz_run=create_quiz,
            list_quiz_runs=list_quizzes,
            get_quiz_run=get_quiz,
            cancel_quiz_run=cancel_quiz,
            get_results=get_results,
            compare=compare,
            sync_grades=sync_grades,
        ),
        inbox=inbox,
    )

    async def unused_ask(prompt: str) -> AgentOutput:
        raise AssertionError("AI ask must not run for quiz intents")

    bot = Bot(
        sender,
        BotStore(tmp_path / "data"),
        SnapshotStore(tmp_path / "data"),
        unused_ask,
        quizzes=ctrl,
        now=lambda: now,
    )
    count = await bot.poll_once(wait=1)
    assert count == 5
    assert len(created_requests) == 1
    assert created_requests[0].quiz_id == "42"
    assert synced_ids == [run_id]

    methods = [m for m, _ in sent_calls]
    assert "sendDocument" in methods
    assert "answerCallbackQuery" in methods
    # Stranger callback never answered
    cb_ids = [b["callback_query_id"] for m, b in sent_calls if m == "answerCallbackQuery"]
    assert "cb-stranger" not in cb_ids
    assert "cb-csv" in cb_ids
    assert "cb-sync" in cb_ids

    all_texts = "\n".join(str(b.get("text", "")) for m, b in sent_calls if m == "sendMessage")
    assert "Ejecución de cuestionario finalizada" in all_texts
    assert "Evaluación de cuestionario completada" in all_texts


def test_quiz_cli_targets_and_doctor(tmp_path):
    runner = CliRunner()
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )
    res_add = runner.invoke(
        app,
        [
            "quiz",
            "targets",
            "add",
            "--slug",
            "moodle-lab",
            "--label",
            "Lab",
            "--url",
            "https://lab.example.edu",
            "--local-only",
        ],
        obj=state,
    )
    assert res_add.exit_code == 0, res_add.output

    res_list = runner.invoke(app, ["quiz", "targets", "list"], obj=state)
    assert res_list.exit_code == 0
    assert "moodle-lab" in res_list.output

    res_doc = runner.invoke(app, ["quiz", "doctor"], obj=state)
    assert res_doc.exit_code == 0, res_doc.output
    assert "MCP SDK" in res_doc.output
    assert "Multimodal" in res_doc.output

    # Resolve registered URL, reject unregistered domain, and manage local defaults
    res_ok = runner.invoke(
        app,
        [
            "quiz",
            "resolve",
            "https://lab.example.edu/mod/quiz/attempt.php?attempt=77&cmid=42",
        ],
        obj=state,
    )
    assert res_ok.exit_code == 0, res_ok.output
    assert "moodle-lab" in res_ok.output
    assert "attempt_id=77" in _plain(res_ok.output)

    res_unreg = runner.invoke(
        app,
        ["quiz", "resolve", "https://unknown.example.edu/mod/quiz/view.php?id=5"],
        obj=state,
    )
    assert res_unreg.exit_code != 0

    res_set = runner.invoke(
        app,
        [
            "quiz",
            "defaults",
            "set",
            "--mode",
            "mcp",
            "--provider",
            "ollama",
            "--model",
            "llama3.2-vision",
            "--question-timeout-ms",
            "20000",
        ],
        obj=state,
    )
    assert res_set.exit_code == 0, res_set.output
    res_show = runner.invoke(app, ["quiz", "defaults", "show"], obj=state)
    assert res_show.exit_code == 0
    assert "llama3.2-vision" in res_show.output

    # Manage default account & quiz password via `connections` alias
    res_def = runner.invoke(app, ["quiz", "connections", "set-default", "moodle-lab"], obj=state)
    assert res_def.exit_code == 0, res_def.output
    res_qpwd = runner.invoke(
        app,
        ["quiz", "connections", "quiz-password", "moodle-lab", "42"],
        input="secret-quiz-pass\n",
        obj=state,
    )
    assert res_qpwd.exit_code == 0, res_qpwd.output
    assert "secret-quiz-pass" not in res_qpwd.output


async def test_telegram_moodle_url_only_with_defaults_nl_review_and_unregistered(tmp_path):
    now = datetime.now(UTC)
    run_id = uuid4()
    runs: dict[UUID, QuizRunView] = {run_id: _make_run(run_id)}
    created: list[QuizCreateRequest] = []
    synced: list[UUID] = []

    target_view = QuizTargetView(
        id=uuid4(),
        slug="moodle-lab",
        label="Lab",
        base_url="https://lab.example.edu",
        allowed_hosts=["lab.example.edu"],
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    user_defaults = QuizUserDefaults(
        default_target="moodle-lab",
        mode=QuizMode.MCP,
        engine=QuizEngine.REST,
        provider=AIProviderName.OLLAMA,
        model="llama3.2-vision",
        execution=QuizExecutionConfig(question_timeout_ms=25_000, exam_timeout_ms=300_000),
    )

    async def list_targets():
        return [target_view]

    async def create_quiz(req: QuizCreateRequest):
        created.append(req)
        new_id = uuid4()
        view = _make_run(new_id).model_copy(
            update={
                "quiz_id": req.quiz_id or "42",
                "mode": req.mode or QuizMode.MCP,
                "provider": (req.provider or AIProviderName.OLLAMA).value,
                "model": req.model or "llama3.2-vision",
            }
        )
        runs[new_id] = view
        return view

    async def list_quizzes():
        return list(runs.values())

    async def get_quiz(rid: UUID):
        return runs[rid]

    async def cancel_quiz(rid: UUID, reason: str | None):
        return runs[rid]

    async def get_results(rid: UUID):
        return QuizResultsResponse(run=runs[rid])

    async def compare(quiz_id: str | None):
        return QuizCompareResponse(items=[])

    async def sync_grades(rid: UUID):
        synced.append(rid)
        return QuizSyncGradesResponse(run_id=rid, job_id=uuid4(), status="QUEUED")

    async def get_defaults():
        return user_defaults

    ctrl = QuizTelegramController(
        QuizApiBridge(
            list_targets=list_targets,
            create_quiz_run=create_quiz,
            list_quiz_runs=list_quizzes,
            get_quiz_run=get_quiz,
            cancel_quiz_run=cancel_quiz,
            get_results=get_results,
            compare=compare,
            sync_grades=sync_grades,
            get_defaults=get_defaults,
        )
    )

    # 1. URL ONLY -> auto-detected without saying "quiz" & inherits user defaults!
    r1 = await ctrl.try_natural_language("https://lab.example.edu/mod/quiz/view.php?id=42")
    assert r1 is not None
    assert "Cuestionario encolado desde enlace" in r1.text
    assert len(created) == 1
    assert created[0].moodle_url == "https://lab.example.edu/mod/quiz/view.php?id=42"
    assert created[0].mode is QuizMode.MCP
    assert created[0].provider is AIProviderName.OLLAMA
    assert created[0].model == "llama3.2-vision"
    assert created[0].execution is not None
    assert created[0].execution.question_timeout_ms == 25_000

    # 2. Attempt URL + natural language overrides
    r2 = await ctrl.try_natural_language(
        "https://lab.example.edu/mod/quiz/attempt.php?attempt=88&cmid=42 "
        "usa openai gpt-4o modo direct timeout 12s"
    )
    assert r2 is not None
    assert "Reanudando intento" in r2.text
    assert created[1].moodle_attempt_id == "88"
    assert created[1].mode is QuizMode.DIRECT
    assert created[1].provider is AIProviderName.OPENAI
    assert created[1].model == "gpt-4o"
    assert created[1].execution is not None
    assert created[1].execution.question_timeout_ms == 12_000

    # 3. Review URL triggers deferred grade sync without re-running exam
    r3 = await ctrl.try_natural_language(
        "https://lab.example.edu/mod/quiz/review.php?attempt=88&cmid=42"
    )
    assert r3 is not None
    assert "Sincronización diferida" in r3.text
    assert len(synced) == 1

    # 4. Unregistered domain prompts to configure connection first (never queues)
    r4 = await ctrl.try_natural_language("https://unknown.example.edu/mod/quiz/view.php?id=5")
    assert r4 is not None
    assert "no está registrado" in r4.text
    assert len(created) == 2

    # 5. Multiple accounts on same domain without default -> inline account selector + callback
    acct_a = target_view.model_copy(
        update={
            "id": uuid4(),
            "slug": "acct-a",
            "account_label": "Cuenta A",
            "base_url": "https://multi.example.edu",
            "allowed_hosts": ["multi.example.edu"],
            "is_default": False,
            "connection_status": MoodleConnectionStatus.CONNECTED,
        }
    )
    acct_b = target_view.model_copy(
        update={
            "id": uuid4(),
            "slug": "acct-b",
            "account_label": "Cuenta B",
            "base_url": "https://multi.example.edu",
            "allowed_hosts": ["multi.example.edu"],
            "is_default": False,
            "connection_status": MoodleConnectionStatus.AWAITING_MANUAL_AUTH,
        }
    )

    async def list_multi_targets():
        return [target_view, acct_a, acct_b]

    ctrl_multi = QuizTelegramController(
        QuizApiBridge(
            list_targets=list_multi_targets,
            create_quiz_run=create_quiz,
            list_quiz_runs=list_quizzes,
            get_quiz_run=get_quiz,
            cancel_quiz_run=cancel_quiz,
            get_results=get_results,
            compare=compare,
            sync_grades=sync_grades,
            get_defaults=get_defaults,
        )
    )
    r_amb = await ctrl_multi.try_natural_language(
        "https://multi.example.edu/mod/quiz/view.php?id=77"
    )
    assert r_amb is not None
    assert "cuentas Moodle" in r_amb.text
    assert r_amb.reply_markup is not None
    cb_msg, cb_reply = await ctrl_multi.handle_callback("quiz:sel:acct-a")
    assert "acct-a" in cb_msg
    assert cb_reply is not None
    assert created[-1].target == "acct-a"

    # 6. Manual auth notification formatting never leaks secrets and includes action hint
    from ponki_worker.quizzes.telegram_control import format_manual_auth_notification

    ma_text, ma_kb = format_manual_auth_notification(
        {
            "target": "acct-b",
            "status": "awaiting_manual_auth",
            "detail": "2FA requerido en Moodle",
        }
    )
    assert "Intervención manual requerida" in ma_text
    assert "acct-b" in ma_text
    assert ma_kb["inline_keyboard"][0][0]["callback_data"] == "quiz:targets"

    # 7. Spanish multi-line Direct Mode + "Máximo N segundos por pregunta" + Moodle URL
    r_es = await ctrl.try_natural_language(
        "Ejecuta este examen con OpenCode.\n"
        "Modo directo.\n"
        "Máximo 5 segundos por pregunta.\n\n"
        "https://lab.example.edu/mod/quiz/view.php?id=42"
    )
    assert r_es is not None
    assert created[-1].mode is QuizMode.DIRECT
    assert created[-1].provider is AIProviderName.OPENCODE
    assert created[-1].quiz_id == "42"
    assert created[-1].execution is not None
    assert created[-1].execution.question_timeout_ms == 5_000


def test_cli_quiz_connections_login_opens_browser_and_persists_cookies(tmp_path, monkeypatch):
    from ponki_contracts.quizzes import MoodleConnectionStatus
    from ponki_worker.cli import CliState, app
    from ponki_worker.credentials import CredentialStore
    from ponki_worker.integrations.moodle.session import MoodleTargetStore
    from ponki_worker.quizzes import cli as quiz_cli

    runner = CliRunner()
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )
    res_add = runner.invoke(
        app,
        [
            "quiz",
            "connections",
            "add",
            "--slug",
            "uedi-web",
            "--label",
            "UEDi Web",
            "--url",
            "https://lab.example.edu/campus",
            "--auth-mode",
            "persistent_session",
            "--default",
            "--local-only",
        ],
        obj=state,
    )
    assert res_add.exit_code == 0, res_add.output

    captured: dict[str, object] = {}

    async def fake_open_browser(target, *, login_url, wait_for_user, config_dir=None):
        captured["slug"] = target.slug
        captured["login_url"] = login_url
        captured["config_dir"] = config_dir
        await wait_for_user()
        return {"MoodleSession": "secret-session-cookie-value"}

    monkeypatch.setattr(quiz_cli, "open_manual_login_browser", fake_open_browser)

    res_login = runner.invoke(
        app,
        ["quiz", "connections", "login", "uedi-web"],
        input="\n",
        obj=state,
    )
    assert res_login.exit_code == 0, res_login.output
    assert "secret-session-cookie-value" not in res_login.output
    assert captured["slug"] == "uedi-web"
    assert captured["login_url"] == "https://lab.example.edu/campus/login/index.php"

    saved = MoodleTargetStore(tmp_path / "cfg").require_authorized("uedi-web")
    assert saved.connection_status is MoodleConnectionStatus.CONNECTED
    assert saved.cookies == {"MoodleSession": "secret-session-cookie-value"}

    # --no-browser prepares the profile without launching Chromium
    called_no_browser = False

    async def should_not_open(*args, **kwargs):
        nonlocal called_no_browser
        called_no_browser = True
        return {}

    monkeypatch.setattr(quiz_cli, "open_manual_login_browser", should_not_open)
    res_no_browser = runner.invoke(
        app,
        ["quiz", "connections", "login", "uedi-web", "--no-browser"],
        obj=state,
    )
    assert res_no_browser.exit_code == 0, res_no_browser.output
    assert not called_no_browser
    assert "Persistent browser profile prepared" in _plain(res_no_browser.output)


async def test_open_manual_login_browser_missing_playwright(tmp_path, monkeypatch):
    import pytest

    from ponki_worker.integrations.moodle import browser as moodle_browser
    from ponki_worker.integrations.moodle.errors import MoodleSessionError
    from ponki_worker.integrations.moodle.session import MoodleLabTarget

    monkeypatch.setattr(moodle_browser, "playwright_installed", lambda: False)
    target = MoodleLabTarget(
        slug="uedi-web",
        label="UEDi Web",
        base_url="https://lab.example.edu/campus",
    )

    async def noop() -> None:
        return None

    with pytest.raises(MoodleSessionError, match="Playwright"):
        await moodle_browser.open_manual_login_browser(
            target,
            login_url="https://lab.example.edu/campus/login/index.php",
            wait_for_user=noop,
            config_dir=tmp_path,
        )


async def test_persistent_session_authenticates_via_my_and_waits_for_silent_sso():
    from ponki_contracts.quizzes import MoodleAuthMode
    from ponki_worker.integrations.moodle.session import MoodleLabTarget
    from ponki_worker.integrations.moodle.transports.browser import BrowserMoodleTransport

    class FakeSession:
        def __init__(self, steps):
            self.steps = list(steps)
            self.navigated: list[str] = []
            self._idx = 0

        async def navigate(self, url: str) -> None:
            self.navigated.append(url)

        async def evaluate(self, script: str):
            if "document.readyState" in script:
                return True
            if "outerHTML" in script:
                return "<html><body>oauth2</body></html>"
            state = self.steps[min(self._idx, len(self.steps) - 1)]
            self._idx += 1
            return state["auth"]

        async def current_url(self) -> str:
            return self.steps[min(self._idx, len(self.steps) - 1)]["url"]

        async def screenshot(self, selector: str | None = None):
            return None

        async def cookies(self) -> dict[str, str]:
            return {"MoodleSession": "fresh"}

        async def close(self) -> None:
            return None

    target = MoodleLabTarget(
        slug="uedi-web",
        label="UEDi Web",
        base_url="https://lab.example.edu/campus",
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
    )

    # 1. Active session on /my/ never visits /login/index.php
    sess_active = FakeSession([{"url": "https://lab.example.edu/campus/my/", "auth": True}])
    t1 = BrowserMoodleTransport(target, sess_active)
    res1 = await t1.authenticate()
    assert res1 == {"authenticated": True, "relogin": False}
    assert sess_active.navigated == ["https://lab.example.edu/campus/my/"]

    # 2. Silent SSO starts on /auth/oauth2/ and redirects back to /my/ authenticated
    sess_silent = FakeSession(
        [
            {"url": "https://lab.example.edu/campus/auth/oauth2/login.php", "auth": False},
            {"url": "https://lab.example.edu/campus/auth/oauth2/login.php", "auth": False},
            {"url": "https://lab.example.edu/campus/my/", "auth": True},
        ]
    )
    t2 = BrowserMoodleTransport(target, sess_silent)
    res2 = await t2.authenticate()
    assert res2 == {"authenticated": True, "relogin": True}
    assert sess_silent.navigated == ["https://lab.example.edu/campus/my/"]


async def test_browser_start_attempt_confirms_timed_modal_and_waits_for_questions():
    import pytest

    from ponki_contracts.quizzes import MoodleAuthMode
    from ponki_worker.integrations.moodle.session import MoodleLabTarget
    from ponki_worker.integrations.moodle.transports.browser import BrowserMoodleTransport

    class TimedModalSession:
        def __init__(self):
            self.stage = "view"
            self.modal_confirmed = False

        async def navigate(self, url: str) -> None:
            self.stage = "view"

        async def evaluate(self, script: str):
            if "document.readyState" in script and "querySelector('.que')" not in script:
                return True
            if "outerHTML" in script:
                return "<html><body>view quiz</body></html>"
            if "startattempt.php" in script:
                self.stage = "modal"
                return "started"
            if "modal_confirmed" in script:
                self.modal_confirmed = True
                self.stage = "attempt_ready"
                return "modal_confirmed"
            if "modal.show" in script:
                return self.stage in ("modal", "attempt_ready")
            if "querySelector('.que')" in script:
                return self.stage == "attempt_ready"
            return None

        async def current_url(self) -> str:
            if self.stage == "attempt_ready":
                return "https://lab.example.edu/campus/mod/quiz/attempt.php?attempt=777&cmid=42"
            return "https://lab.example.edu/campus/mod/quiz/view.php?id=42"

        async def screenshot(self, selector: str | None = None):
            return None

        async def cookies(self) -> dict[str, str]:
            return {}

        async def close(self) -> None:
            return None

    target = MoodleLabTarget(
        slug="uedi-web",
        label="UEDi Web",
        base_url="https://lab.example.edu/campus",
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
    )
    sess = TimedModalSession()
    transport = BrowserMoodleTransport(target, sess)
    att_id = await transport.start_or_resume_attempt("42")
    assert sess.modal_confirmed
    assert att_id == "777"

    # Diagnostic detail when attempt page never loads
    class StuckSession(TimedModalSession):
        async def evaluate(self, script: str):
            if "document.readyState" in script and "querySelector('.que')" not in script:
                return True
            if "outerHTML" in script:
                return "<html><body>view quiz</body></html>"
            if "startattempt.php" in script:
                return "started"
            if "modal_confirmed" in script:
                return "no_modal"
            return False

    from ponki_worker.integrations.moodle.errors import MoodleError

    stuck_transport = BrowserMoodleTransport(target, StuckSession())
    monkeypatch_wait = stuck_transport._wait_for_condition

    async def fast_wait(js: str, *, wait_seconds: float = 10.0) -> bool:
        return await monkeypatch_wait(js, wait_seconds=0.02)

    stuck_transport._wait_for_condition = fast_wait  # type: ignore[method-assign]
    with pytest.raises(
        MoodleError, match=r"action=started, modal=no_modal, path=/campus/mod/quiz/view\.php"
    ):
        await stuck_transport.start_or_resume_attempt("42")


async def test_browser_start_attempt_does_not_confuse_startattempt_url_with_attempt_url():
    from ponki_contracts.quizzes import MoodleAuthMode
    from ponki_worker.integrations.moodle.session import MoodleLabTarget
    from ponki_worker.integrations.moodle.transports.browser import BrowserMoodleTransport

    seen_modal_scripts: list[str] = []

    class PreflightPageSession:
        def __init__(self):
            self.stage = "view"

        async def navigate(self, url: str) -> None:
            self.stage = "view"

        async def evaluate(self, script: str):
            if "document.readyState" in script and "querySelector('.que')" not in script:
                return True
            if "outerHTML" in script:
                return "<html><body>view quiz</body></html>"
            if 'form[action*="startattempt.php"]' in script:
                self.stage = "startattempt"
                return "started"
            if "already_in_attempt" in script:
                seen_modal_scripts.append(script)
                assert "location.pathname.endsWith('/attempt.php')" in script
                self.stage = "attempt_ready"
                return "preflight_confirmed"
            if "mod_quiz_preflight_form" in script:
                return self.stage == "startattempt"
            if "querySelector('.que')" in script:
                return self.stage == "attempt_ready"
            return None

        async def current_url(self) -> str:
            if self.stage == "attempt_ready":
                return "https://lab.example.edu/campus/mod/quiz/attempt.php?attempt=888&cmid=42"
            if self.stage == "startattempt":
                return "https://lab.example.edu/campus/mod/quiz/startattempt.php"
            return "https://lab.example.edu/campus/mod/quiz/view.php?id=42"

        async def screenshot(self, selector: str | None = None):
            return None

        async def cookies(self) -> dict[str, str]:
            return {}

        async def close(self) -> None:
            return None

    target = MoodleLabTarget(
        slug="uedi-web",
        label="UEDi Web",
        base_url="https://lab.example.edu/campus",
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
    )
    transport = BrowserMoodleTransport(target, PreflightPageSession())
    att_id = await transport.start_or_resume_attempt("42")
    assert att_id == "888"
    assert len(seen_modal_scripts) == 1


async def test_direct_runner_fails_without_finishing_when_zero_questions():
    import asyncio

    from ponki_contracts.quizzes import ExecutionStatus, QuizJobPayload
    from ponki_worker.quizzes.direct_runner import DirectQuizRunner
    from ponki_worker.quizzes.timer import QuizTimer

    class EmptyService:
        def __init__(self):
            self.finished_called = False
            self.question_stats: dict[str, object] = {}

        async def quiz_start(self):
            return {"attempt_id": "555"}

        async def read_question(self):
            return None

        async def finish_quiz(self):
            self.finished_called = True
            return {"finished": True}

    class DummyProvider:
        name = "dummy"
        model = "dummy-1"

        async def solve(self, *_args, **_kwargs):
            raise AssertionError("should not solve when 0 questions")

    svc = EmptyService()
    payload = QuizJobPayload(target="uedi-web", quiz_id="42", model="dummy-1")
    runner = DirectQuizRunner(
        run_id="r1",
        payload=payload,
        service=svc,  # type: ignore[arg-type]
        provider=DummyProvider(),  # type: ignore[arg-type]
        timer=QuizTimer(payload.execution),
        cancel_event=asyncio.Event(),
    )
    outcome = await runner.run()
    assert outcome.execution_status is ExecutionStatus.FAILED
    assert not svc.finished_called
    assert outcome.error_message
    assert "0 preguntas" in outcome.error_message


def test_cli_standalone_local_results_status_export_sync_and_remove(tmp_path, monkeypatch):
    from ponki_contracts.quizzes import (
        QuizJobResult,
        QuizQuestionResultIn,
    )
    from ponki_worker.integrations.moodle.session import MoodleTargetStore
    from ponki_worker.quizzes import cli as quiz_cli
    from ponki_worker.quizzes.storage import LocalQuizStore

    runner = CliRunner()
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )

    # 1. Register local connection + remove with profile cleanup
    res_add = runner.invoke(
        app,
        [
            "quiz",
            "connections",
            "add",
            "--slug",
            "moodle-local",
            "--label",
            "Local Test",
            "--url",
            "https://lab.example.edu",
            "--auth-mode",
            "persistent_session",
            "--default",
            "--local-only",
        ],
        obj=state,
    )
    assert res_add.exit_code == 0, res_add.output
    saved_target = MoodleTargetStore(tmp_path / "cfg").require_authorized("moodle-local")
    profile_dir = saved_target.effective_profile_dir(tmp_path / "cfg")
    assert profile_dir.is_dir()

    # 2. Seed a local quiz run in SQLite and inspect via status/results/export using prefix
    store = LocalQuizStore(tmp_path / "data")
    run_id = uuid4()
    prefix = str(run_id)[:8]
    store.save_run(
        run_id=str(run_id),
        target_slug="moodle-local",
        quiz_id="42",
        mode="direct",
        engine="rest",
        provider="ollama",
        model="llama3.2",
        config={"quiz_id": "42"},
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=EvaluationStatus.PENDING,
        moodle_attempt_id="99",
    )
    store.save_question(
        str(run_id),
        QuizQuestionRecord(
            question_id="q1",
            question_key="qk_11112222",
            question_index=0,
            question_type=QuestionType.SINGLE_CHOICE,
            content=[{"type": "text", "value": "2 + 2?"}],
        ),
    )
    store.save_result(
        str(run_id),
        QuizQuestionResultIn(
            question_id="q1",
            question_key="qk_11112222",
            question_index=0,
            question_type=QuestionType.SINGLE_CHOICE,
            provider="ollama",
            model="llama3.2",
            extraction_ms=5.0,
            inference_ms=40.0,
            submission_ms=5.0,
            total_ms=50.0,
            status=QuestionStatus.ANSWERED,
            correct=True,
            score=1.0,
            max_score=1.0,
        ),
    )

    res_status = runner.invoke(app, ["quiz", "status", prefix, "--local"], obj=state)
    assert res_status.exit_code == 0, res_status.output
    assert "moodle-local" in res_status.output

    res_results = runner.invoke(app, ["quiz", "results", prefix, "--local"], obj=state)
    assert res_results.exit_code == 0, res_results.output
    assert "q1" in res_results.output
    assert "1/1" in res_results.output

    res_results_json = runner.invoke(
        app, ["quiz", "results", prefix, "--local", "--json"], obj=state
    )
    assert res_results_json.exit_code == 0, res_results_json.output
    parsed_res = json.loads(_plain(res_results_json.output))
    assert parsed_res["run"]["run_id"] == str(run_id)
    assert parsed_res["results"][0]["question_id"] == "q1"

    export_path = tmp_path / "out.json"
    res_export = runner.invoke(
        app,
        ["quiz", "export", prefix, "--local", "--format", "json", "--output", str(export_path)],
        obj=state,
    )
    assert res_export.exit_code == 0, res_export.output
    assert export_path.is_file()

    # 3. sync-grades --local calls QuizRunner.sync_deferred_grades without API/admin token
    sync_captured: dict[str, Any] = {}

    class FakeSyncRunner:
        def __init__(self, *, config_dir, data_dir, browser_service=None):
            sync_captured["config_dir"] = config_dir
            sync_captured["data_dir"] = data_dir
            sync_captured["browser_service"] = browser_service

        async def sync_deferred_grades(self, payload, *, engine_override=None):
            sync_captured["payload"] = payload
            sync_captured["engine_override"] = engine_override
            return QuizJobResult(
                quiz_run_id=payload.quiz_run_id,
                execution_status=ExecutionStatus.COMPLETED,
                evaluation_status=EvaluationStatus.GRADED,
                questions_total=1,
                questions_answered=1,
                duration_ms=15,
                accuracy=1.0,
                total_score=1.0,
                max_score=1.0,
            )

    monkeypatch.setattr(quiz_cli, "QuizRunner", FakeSyncRunner)
    res_sync = runner.invoke(app, ["quiz", "sync-grades", prefix, "--local"], obj=state)
    assert res_sync.exit_code == 0, res_sync.output
    assert sync_captured["payload"].quiz_run_id == run_id
    assert sync_captured["payload"].target == "moodle-local"
    assert sync_captured["payload"].moodle_attempt_id == "99"
    assert "evaluation=graded" in _plain(res_sync.output)

    # 4. Remove connection and its local profile directory
    res_rm = runner.invoke(
        app, ["quiz", "connections", "remove", "moodle-local", "--delete-profile"], obj=state
    )
    assert res_rm.exit_code == 0, res_rm.output
    assert MoodleTargetStore(tmp_path / "cfg").get("moodle-local") is None
    assert not profile_dir.exists()

    res_rm_missing = runner.invoke(
        app, ["quiz", "connections", "remove", "moodle-local"], obj=state
    )
    assert res_rm_missing.exit_code != 0


def test_cli_quiz_run_respects_defaults_engine_and_headed_and_inspect(tmp_path, monkeypatch):
    from ponki_contracts.quizzes import QuizJobResult
    from ponki_worker.quizzes import cli as quiz_cli

    runner = CliRunner()
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )
    res_add = runner.invoke(
        app,
        [
            "quiz",
            "connections",
            "add",
            "--slug",
            "lab-web",
            "--label",
            "Lab Web",
            "--url",
            "https://lab.example.edu",
            "--auth-mode",
            "persistent_session",
            "--default",
            "--local-only",
        ],
        obj=state,
    )
    assert res_add.exit_code == 0, res_add.output

    # Set default engine=persistent_browser and provider=ollama
    res_def = runner.invoke(
        app,
        [
            "quiz",
            "defaults",
            "set",
            "--engine",
            "persistent_browser",
            "--provider",
            "ollama",
            "--model",
            "llama3.2",
        ],
        obj=state,
    )
    assert res_def.exit_code == 0, res_def.output

    captured: dict[str, Any] = {"browser_closed": False}

    class FakeBrowserService:
        def __init__(self, *, headless: bool = True, timeout_ms: int = 30_000):
            captured["headless"] = headless

        async def close(self) -> None:
            captured["browser_closed"] = True

    class FakeRunRunner:
        def __init__(self, *, config_dir, data_dir, browser_service=None):
            captured["browser_service"] = browser_service

        async def execute(
            self, payload, *, provider_override=None, leave_open=False, min_duration_ms=None
        ):
            captured["payload"] = payload
            captured["leave_open"] = leave_open
            captured["min_duration_ms"] = min_duration_ms
            return QuizJobResult(
                quiz_run_id=payload.quiz_run_id,
                execution_status=ExecutionStatus.COMPLETED,
                evaluation_status=EvaluationStatus.PENDING,
                questions_total=1,
                questions_answered=1,
                duration_ms=25,
            )

    monkeypatch.setattr(quiz_cli, "PersistentBrowserService", FakeBrowserService)
    monkeypatch.setattr(quiz_cli, "QuizRunner", FakeRunRunner)

    res_run = runner.invoke(
        app,
        [
            "quiz",
            "run",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--headed",
        ],
        obj=state,
    )
    assert res_run.exit_code == 0, res_run.output
    assert captured["payload"].engine is QuizEngine.PERSISTENT_BROWSER
    assert captured["payload"].quiz_run_id is not None
    assert captured["headless"] is False
    assert captured["browser_closed"] is True
    out = json.loads(_plain(res_run.output))
    assert out["quiz_run_id"] == str(captured["payload"].quiz_run_id)

    # Inspect quiz metadata without starting an attempt
    inspect_called: dict[str, Any] = {}

    class FakeClient:
        def __init__(
            self, target, *, engine, browser_service=None, attempt_scope="", config_dir=None
        ):
            inspect_called["engine"] = engine
            inspect_called["config_dir"] = config_dir

        async def connect(self):
            return object()

        async def close(self):
            inspect_called["client_closed"] = True

    class FakeService:
        def __init__(self, target, transport, quiz_id, **kwargs):
            inspect_called["quiz_id"] = quiz_id

        async def initialize(self):
            return {"authenticated": True}

        async def quiz_info(self):
            return {
                "quiz_id": "42",
                "title": "Parcial 1",
                "available": True,
                "can_start": True,
                "can_continue": False,
                "attempts_left": 1,
                "attempt_id": None,
                "time_limit_ms": 1_800_000,
            }

        async def close(self):
            inspect_called["service_closed"] = True

    # Fake transport with session_cookies
    class FakeTransport:
        async def session_cookies(self):
            return {}

    async def fake_connect(self):
        return FakeTransport()

    FakeClient.connect = fake_connect  # type: ignore[method-assign]
    monkeypatch.setattr(quiz_cli, "MoodleClient", FakeClient)
    monkeypatch.setattr(quiz_cli, "MoodleService", FakeService)

    res_inspect = runner.invoke(
        app,
        [
            "quiz",
            "inspect",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--json",
        ],
        obj=state,
    )
    assert res_inspect.exit_code == 0, res_inspect.output
    info = json.loads(_plain(res_inspect.output))
    assert info["title"] == "Parcial 1"
    assert info["can_start"] is True
    assert inspect_called["engine"] is QuizEngine.PERSISTENT_BROWSER
    assert inspect_called["service_closed"] is True

    # --provider antigravity routes through AntigravityAdapter + ChatProvider in direct mode
    agy_captured: dict[str, Any] = {}

    class FakeAgyAdapter:
        name = "antigravity"

        def __init__(self, paths, *, model=None, effort=None):
            agy_captured["model"] = model
            agy_captured["effort"] = effort

        def problem(self):
            return None

        def model(self):
            return agy_captured["model"] or "default"

    class FakeAgyRunner:
        def __init__(self, *, config_dir, data_dir, browser_service=None):
            pass

        async def execute(
            self, payload, *, provider_override=None, leave_open=False, min_duration_ms=None
        ):
            agy_captured["payload"] = payload
            agy_captured["override"] = provider_override
            agy_captured["leave_open"] = leave_open
            agy_captured["min_duration_ms"] = min_duration_ms
            return QuizJobResult(
                quiz_run_id=payload.quiz_run_id,
                execution_status=ExecutionStatus.COMPLETED,
                evaluation_status=EvaluationStatus.PENDING,
                questions_total=1,
                questions_answered=1,
                duration_ms=10,
            )

    monkeypatch.setattr(quiz_cli, "AntigravityAdapter", FakeAgyAdapter)
    monkeypatch.setattr(quiz_cli, "QuizRunner", FakeAgyRunner)
    res_agy = runner.invoke(
        app,
        [
            "quiz",
            "run",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--provider",
            "antigravity",
            "--model",
            "gemini-2.5-pro",
            "--effort",
            "high",
        ],
        obj=state,
    )
    assert res_agy.exit_code == 0, res_agy.output
    assert agy_captured["payload"].provider.value == "antigravity"
    assert agy_captured["payload"].model == "gemini-2.5-pro"
    assert agy_captured["effort"] == "high"
    assert agy_captured["override"] is not None

    # antigravity rejects --mode mcp cleanly
    res_agy_mcp = runner.invoke(
        app,
        [
            "quiz",
            "run",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--provider",
            "antigravity",
            "--mode",
            "mcp",
        ],
        obj=state,
    )
    assert res_agy_mcp.exit_code != 0
    assert "direct" in _plain(res_agy_mcp.output)

    # --no-submit passes leave_open=True to QuizRunner.execute
    res_no_sub = runner.invoke(
        app,
        [
            "quiz",
            "run",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--provider",
            "antigravity",
            "--no-submit",
        ],
        obj=state,
    )
    assert res_no_sub.exit_code == 0, res_no_sub.output
    assert agy_captured["leave_open"] is True
    # Without explicit --exam-timeout-ms, local run avoids the 10-min cutoff (uses 4 h max)
    assert agy_captured["payload"].execution.exam_timeout_ms == 14_400_000

    # --min-duration-minutes passes min_duration_ms to QuizRunner.execute
    res_min_dur = runner.invoke(
        app,
        [
            "quiz",
            "run",
            "--url",
            "https://lab.example.edu/mod/quiz/view.php?id=42",
            "--provider",
            "antigravity",
            "--min-duration-minutes",
            "20",
        ],
        obj=state,
    )
    assert res_min_dur.exit_code == 0, res_min_dur.output
    assert agy_captured["min_duration_ms"] == 1_200_000


async def test_direct_runner_leave_open_answers_without_finishing():
    import asyncio

    from ponki_contracts.quizzes import ExecutionStatus, QuizJobPayload
    from ponki_worker.providers.base import ProviderAnswer
    from ponki_worker.quizzes.direct_runner import DirectQuizRunner
    from ponki_worker.quizzes.timer import QuizTimer

    class OneQuestionService:
        def __init__(self):
            self.submitted: list[dict[str, Any]] = []
            self.finished_called = False
            self.question_stats: dict[str, object] = {}
            self._read = False

        async def quiz_start(self):
            return {"attempt_id": "901"}

        async def read_question(self):
            if self._read:
                return None
            self._read = True
            return QuizQuestionRecord(
                question_id="q1",
                question_key="qk_abcd1234",
                question_index=0,
                question_type=QuestionType.SINGLE_CHOICE,
                content=[{"type": "text", "value": "2+2?"}],
                options=[
                    {
                        "id": 0,
                        "option_key": "ok_00000001",
                        "content": [{"type": "text", "value": "4"}],
                    }
                ],
            )

        def validate_answer_payload(self, question, *, selected, text, fields):
            return ["ok_00000001"]

        async def submit_answer(self, **kwargs):
            self.submitted.append(kwargs)
            return {"ok": True, "selected_option_keys": ["ok_00000001"]}

        async def advance_cursor(self):
            return False

        async def finish_quiz(self):
            self.finished_called = True
            return {"finished": True}

    class FixedProvider:
        name = "dummy"
        model = "dummy-1"

        async def solve(self, question, **_kwargs):
            return ProviderAnswer(question_id=question.question_id, selected=[0])

    svc = OneQuestionService()
    payload = QuizJobPayload(target="uedi-web", quiz_id="42", model="dummy-1")
    runner = DirectQuizRunner(
        run_id="r-open",
        payload=payload,
        service=svc,  # type: ignore[arg-type]
        provider=FixedProvider(),  # type: ignore[arg-type]
        timer=QuizTimer(payload.execution),
        cancel_event=asyncio.Event(),
        leave_open=True,
    )
    outcome = await runner.run()
    assert len(svc.submitted) == 1
    assert not svc.finished_called
    assert outcome.left_open is True
    assert outcome.execution_status is ExecutionStatus.PARTIALLY_COMPLETED


async def test_direct_runner_never_submits_when_exam_timeout_cuts_quiz_short():
    import asyncio

    from ponki_contracts.quizzes import ExecutionStatus, QuizExecutionConfig, QuizJobPayload
    from ponki_worker.providers.base import ProviderAnswer
    from ponki_worker.quizzes.direct_runner import DirectQuizRunner
    from ponki_worker.quizzes.timer import QuizTimer

    class TwoQuestionService:
        def __init__(self):
            self.submitted: list[dict[str, Any]] = []
            self.finished_called = False
            self.question_stats: dict[str, object] = {}
            self._idx = 0

        async def quiz_start(self):
            return {"attempt_id": "902"}

        async def read_question(self):
            if self._idx >= 2:
                return None
            i = self._idx
            return QuizQuestionRecord(
                question_id=f"q{i + 1}",
                question_key=f"qk_abcd123{i}",
                question_index=i,
                question_type=QuestionType.SINGLE_CHOICE,
                content=[{"type": "text", "value": f"Question {i + 1}?"}],
                options=[
                    {
                        "id": 0,
                        "option_key": f"ok_0000000{i}",
                        "content": [{"type": "text", "value": "A"}],
                    }
                ],
            )

        def validate_answer_payload(self, question, *, selected, text, fields):
            return [question.options[0].option_key]

        async def submit_answer(self, **kwargs):
            self.submitted.append(kwargs)
            return {"ok": True, "selected_option_keys": ["ok_00000000"]}

        async def advance_cursor(self):
            self._idx += 1
            return self._idx < 2

        async def finish_quiz(self):
            self.finished_called = True
            return {"finished": True}

    class ExpiringProvider:
        name = "dummy"
        model = "dummy-1"

        def __init__(self, timer: QuizTimer):
            self._timer = timer

        async def solve(self, question, **_kwargs):
            # Force exam_deadline to expire after Q1 so Q2 is left unanswered.
            self._timer.exam_deadline.ends_at -= 3600.0
            return ProviderAnswer(question_id=question.question_id, selected=[0])

    svc = TwoQuestionService()
    payload = QuizJobPayload(
        target="uedi-web",
        quiz_id="42",
        model="dummy-1",
        execution=QuizExecutionConfig(question_timeout_ms=5_000, exam_timeout_ms=60_000),
    )
    timer = QuizTimer(payload.execution)
    runner = DirectQuizRunner(
        run_id="r-partial",
        payload=payload,
        service=svc,  # type: ignore[arg-type]
        provider=ExpiringProvider(timer),  # type: ignore[arg-type]
        timer=timer,
        cancel_event=asyncio.Event(),
        leave_open=False,
    )
    outcome = await runner.run()
    assert len(outcome.results) == 1
    assert not svc.finished_called
    assert outcome.left_open is True
    assert outcome.execution_status is ExecutionStatus.PARTIALLY_COMPLETED


async def test_direct_runner_waits_for_min_duration_before_finishing():
    import asyncio
    import time

    from ponki_contracts.quizzes import ExecutionStatus, QuizExecutionConfig, QuizJobPayload
    from ponki_worker.providers.base import ProviderAnswer
    from ponki_worker.quizzes.direct_runner import DirectQuizRunner
    from ponki_worker.quizzes.timer import QuizTimer

    class QuickService:
        def __init__(self):
            self.finished_at: float | None = None
            self.question_stats: dict[str, object] = {}
            self._read = False

        async def quiz_start(self):
            return {"attempt_id": "903"}

        async def read_question(self):
            if self._read:
                return None
            self._read = True
            return QuizQuestionRecord(
                question_id="q1",
                question_key="qk_abcd9999",
                question_index=0,
                question_type=QuestionType.SINGLE_CHOICE,
                content=[{"type": "text", "value": "1+1?"}],
                options=[
                    {
                        "id": 0,
                        "option_key": "ok_00009999",
                        "content": [{"type": "text", "value": "2"}],
                    }
                ],
            )

        def validate_answer_payload(self, question, *, selected, text, fields):
            return ["ok_00009999"]

        async def submit_answer(self, **kwargs):
            return {"ok": True, "selected_option_keys": ["ok_00009999"]}

        async def advance_cursor(self):
            return False

        async def remaining_time(self):
            return None

        async def finish_quiz(self):
            self.finished_at = time.monotonic()
            return {"finished": True}

    class InstantProvider:
        name = "dummy"
        model = "dummy-1"

        async def solve(self, question, **_kwargs):
            return ProviderAnswer(question_id=question.question_id, selected=[0])

    svc = QuickService()
    payload = QuizJobPayload(
        target="uedi-web",
        quiz_id="42",
        model="dummy-1",
        execution=QuizExecutionConfig(question_timeout_ms=5_000, exam_timeout_ms=60_000),
    )
    t0 = time.monotonic()
    runner = DirectQuizRunner(
        run_id="r-wait",
        payload=payload,
        service=svc,  # type: ignore[arg-type]
        provider=InstantProvider(),  # type: ignore[arg-type]
        timer=QuizTimer(payload.execution),
        cancel_event=asyncio.Event(),
        min_duration_ms=120,
    )
    outcome = await runner.run()
    assert svc.finished_at is not None
    assert (svc.finished_at - t0) * 1000.0 >= 100.0
    assert outcome.execution_status is ExecutionStatus.COMPLETED

    # Never waits past Moodle's real remaining timer (keeps 15s safety margin)
    timer2 = QuizTimer(payload.execution)
    t1 = time.monotonic()
    cancelled = await timer2.wait_for_min_duration(60_000, moodle_remaining_ms=10_000)
    assert cancelled is False
    assert (time.monotonic() - t1) < 0.2


async def test_external_portal_auto_login_and_cli_credentials(tmp_path):
    import pytest

    from ponki_worker.integrations.moodle.errors import MoodleManualAuthRequiredError
    from ponki_worker.integrations.moodle.session import MoodleLabTarget, MoodleTargetStore
    from ponki_worker.integrations.moodle.transports.browser import BrowserMoodleTransport

    class ExternalPortalSession:
        def __init__(self, portal_url: str, portal_html: str):
            self.portal_url = portal_url
            self.portal_html = portal_html
            self.submitted = False
            self.logged_in = False

        async def navigate(self, url: str) -> None:
            return None

        async def evaluate(self, script: str):
            if "document.readyState !== 'loading'" in script:
                return True
            if "outerHTML" in script:
                return "<html><body>campus</body></html>" if self.logged_in else self.portal_html
            if "HTMLInputElement.prototype" in script:
                self.submitted = True
                self.logged_in = True
                return "submitted"
            return self.logged_in

        async def current_url(self) -> str:
            return "https://lab.example.edu/campus/my/" if self.logged_in else self.portal_url

        async def screenshot(self, selector: str | None = None):
            return None

        async def cookies(self) -> dict[str, str]:
            return {"MoodleSession": "refreshed"}

        async def close(self) -> None:
            return None

    target = MoodleLabTarget(
        slug="lab-sso",
        label="Lab SSO",
        base_url="https://lab.example.edu/campus",
        allowed_login_hosts=["sso.example.edu"],
        auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
        username="202012345",
        password=SecretStr("top-secret-pass"),
    )

    s_ok = ExternalPortalSession(
        "https://sso.example.edu/login",
        "<html><body><form><input name='usuario'><input type='password'></form></body></html>",
    )
    t_ok = BrowserMoodleTransport(target, s_ok)

    async def fast_wait(js: str, *, wait_seconds: float = 10.0) -> bool:
        return bool(await s_ok.evaluate(js))

    t_ok._wait_for_condition = fast_wait  # type: ignore[method-assign]
    assert await t_ok.authenticate() == {"authenticated": True, "relogin": True}
    assert s_ok.submitted is True

    # Unauthorized host or CAPTCHA never submits password
    for bad_url, bad_html in (
        (
            "https://evil.example.net/login",
            "<html><body><form><input name='usuario'><input type='password'></form></body></html>",
        ),
        (
            "https://sso.example.edu/login",
            '<html><body><div class="cf-turnstile"></div><input type="password"></body></html>',
        ),
    ):
        sess = ExternalPortalSession(bad_url, bad_html)
        tr = BrowserMoodleTransport(target, sess)

        async def _fw(js: str, *, wait_seconds: float = 10.0, _s=sess) -> bool:
            return bool(await _s.evaluate(js))

        tr._wait_for_condition = _fw  # type: ignore[method-assign]
        with pytest.raises(MoodleManualAuthRequiredError):
            await tr.authenticate()
        assert sess.submitted is False

    # CLI `ponki quiz connections credentials`
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )
    MoodleTargetStore(tmp_path / "cfg").save(
        MoodleLabTarget(
            slug="campus",
            label="Campus",
            base_url="https://lab.example.edu/campus",
            auth_mode=MoodleAuthMode.PERSISTENT_SESSION,
        )
    )
    out = CliRunner().invoke(
        app,
        [
            "quiz",
            "connections",
            "credentials",
            "campus",
            "--username",
            "202012345",
            "--login-host",
            "sso.example.edu",
        ],
        input="super-secret-pwd\n",
        obj=state,
    )
    assert out.exit_code == 0, out.output
    assert "super-secret-pwd" not in out.output
    saved = MoodleTargetStore(tmp_path / "cfg").require_authorized("campus")
    assert saved.username == "202012345"
    assert "sso.example.edu" in saved.effective_login_hosts()
