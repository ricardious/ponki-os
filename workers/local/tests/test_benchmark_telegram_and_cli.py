"""Tests for Telegram benchmark integration: commands, NL, inline buttons, exports & CLI."""

import json
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import httpx
from pydantic import SecretStr
from typer.testing import CliRunner

from ponki_contracts.benchmarks import (
    AIProviderName,
    BenchmarkCompareResponse,
    BenchmarkComparisonRow,
    BenchmarkCreateRequest,
    BenchmarkEngine,
    BenchmarkExecutionConfig,
    BenchmarkMetricsSummary,
    BenchmarkMode,
    BenchmarkQuestionRecord,
    BenchmarkQuestionResultView,
    BenchmarkResultsResponse,
    BenchmarkRunView,
    BenchmarkSyncGradesResponse,
    BenchmarkTargetView,
    BenchmarkUserDefaults,
    EvaluationStatus,
    ExecutionStatus,
    MoodleAuthMode,
    MoodleConnectionStatus,
    QuestionStatus,
    QuestionType,
)
from ponki_worker.academic.sync import SnapshotStore
from ponki_worker.agents.base import AgentOutput
from ponki_worker.benchmark.telegram_control import (
    BenchmarkApiBridge,
    BenchmarkNotificationInbox,
    BenchmarkTelegramController,
    parse_natural_benchmark_request,
)
from ponki_worker.bot import Bot, BotStore
from ponki_worker.cli import CliState, app
from ponki_worker.credentials import CredentialStore
from ponki_worker.telegram import TelegramConfig, TelegramSender

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    return _ANSI.sub("", text)


def _make_run(
    run_id: UUID, *, eval_status: EvaluationStatus = EvaluationStatus.UNAVAILABLE
) -> BenchmarkRunView:
    now = datetime.now(UTC)
    return BenchmarkRunView(
        id=run_id,
        job_id=uuid4(),
        target_id=uuid4(),
        target_slug="moodle-lab",
        quiz_id="42",
        mode=BenchmarkMode.MCP,
        engine=BenchmarkEngine.PERSISTENT_BROWSER,
        provider="openai",
        model="gpt-4o-mini",
        config={},
        execution_status=ExecutionStatus.COMPLETED,
        evaluation_status=eval_status,
        metrics=BenchmarkMetricsSummary(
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
    parsed = parse_natural_benchmark_request(
        "Corre un benchmark del quiz 42 en moodle-lab con openai gpt-4o "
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


async def test_telegram_bot_benchmark_commands_callbacks_exports_and_notifications(tmp_path):
    now = datetime.now(UTC)
    run_id = uuid4()
    runs: dict[UUID, BenchmarkRunView] = {run_id: _make_run(run_id)}
    created_requests: list[BenchmarkCreateRequest] = []
    synced_ids: list[UUID] = []

    target_view = BenchmarkTargetView(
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

    async def create_bench(req: BenchmarkCreateRequest):
        created_requests.append(req)
        new_id = uuid4()
        view = _make_run(new_id)
        runs[new_id] = view
        return view

    async def list_bench():
        return list(runs.values())

    async def get_bench(rid: UUID):
        return runs[rid]

    async def cancel_bench(rid: UUID, reason: str | None):
        r = runs[rid].model_copy(update={"execution_status": ExecutionStatus.CANCELLED})
        runs[rid] = r
        return r

    async def get_results(rid: UUID):
        r = runs[rid]
        return BenchmarkResultsResponse(
            run=r,
            questions=[
                BenchmarkQuestionRecord(
                    question_id="q1",
                    question_key="qk_12345678",
                    question_index=0,
                    question_type=QuestionType.SINGLE_CHOICE,
                    content=[{"type": "text", "value": "Q1"}],
                )
            ],
            results=[
                BenchmarkQuestionResultView(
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
        return BenchmarkCompareResponse(
            items=[
                BenchmarkComparisonRow(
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
        return BenchmarkSyncGradesResponse(run_id=rid, job_id=uuid4(), status="QUEUED")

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
                "data": "bench:new",
            },
        },
        # Owner command: /bench
        {
            "update_id": 2,
            "message": {
                "date": int(now.timestamp()),
                "chat": {"id": owner_id, "type": "private"},
                "from": {"id": owner_id, "is_bot": False},
                "text": "/bench",
            },
        },
        # Owner natural language benchmark creation
        {
            "update_id": 3,
            "message": {
                "date": int(now.timestamp()),
                "chat": {"id": owner_id, "type": "private"},
                "from": {"id": owner_id, "is_bot": False},
                "text": (
                    "Ejecuta un benchmark del quiz 42 en moodle-lab "
                    "con openai gpt-4o-mini modo mcp timeout 10s"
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
                "data": f"bench:expc:{str(run_id)[:8]}",
            },
        },
        # Owner inline callback: sync deferred grades
        {
            "update_id": 5,
            "callback_query": {
                "id": "cb-sync",
                "from": {"id": owner_id, "is_bot": False},
                "message": {"chat": {"id": owner_id, "type": "private"}},
                "data": f"bench:sync:{str(run_id)[:8]}",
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

    inbox = BenchmarkNotificationInbox(tmp_path / "data")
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
    ctrl = BenchmarkTelegramController(
        BenchmarkApiBridge(
            list_targets=list_targets,
            create_benchmark=create_bench,
            list_benchmarks=list_bench,
            get_benchmark=get_bench,
            cancel_benchmark=cancel_bench,
            get_results=get_results,
            compare=compare,
            sync_grades=sync_grades,
        ),
        inbox=inbox,
    )

    async def unused_ask(prompt: str) -> AgentOutput:
        raise AssertionError("AI ask must not run for benchmark intents")

    bot = Bot(
        sender,
        BotStore(tmp_path / "data"),
        SnapshotStore(tmp_path / "data"),
        unused_ask,
        benchmarks=ctrl,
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
    assert "Ejecución de benchmark finalizada" in all_texts
    assert "Evaluación de benchmark completada" in all_texts


def test_benchmark_cli_targets_and_doctor(tmp_path):
    runner = CliRunner()
    state = CliState(
        api_url="https://api.example.test",
        store=CredentialStore(tmp_path / "cfg"),
        data_dir=tmp_path / "data",
    )
    res_add = runner.invoke(
        app,
        [
            "benchmark",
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

    res_list = runner.invoke(app, ["benchmark", "targets", "list"], obj=state)
    assert res_list.exit_code == 0
    assert "moodle-lab" in res_list.output

    res_doc = runner.invoke(app, ["benchmark", "doctor"], obj=state)
    assert res_doc.exit_code == 0, res_doc.output
    assert "MCP SDK" in res_doc.output
    assert "Multimodal" in res_doc.output

    # Resolve registered URL, reject unregistered domain, and manage local defaults
    res_ok = runner.invoke(
        app,
        [
            "benchmark",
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
        ["benchmark", "resolve", "https://unknown.example.edu/mod/quiz/view.php?id=5"],
        obj=state,
    )
    assert res_unreg.exit_code != 0

    res_set = runner.invoke(
        app,
        [
            "benchmark",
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
    res_show = runner.invoke(app, ["benchmark", "defaults", "show"], obj=state)
    assert res_show.exit_code == 0
    assert "llama3.2-vision" in res_show.output

    # Manage default account & quiz password via `connections` alias
    res_def = runner.invoke(
        app, ["benchmark", "connections", "set-default", "moodle-lab"], obj=state
    )
    assert res_def.exit_code == 0, res_def.output
    res_qpwd = runner.invoke(
        app,
        ["benchmark", "connections", "quiz-password", "moodle-lab", "42"],
        input="secret-quiz-pass\n",
        obj=state,
    )
    assert res_qpwd.exit_code == 0, res_qpwd.output
    assert "secret-quiz-pass" not in res_qpwd.output


async def test_telegram_moodle_url_only_with_defaults_nl_review_and_unregistered(tmp_path):
    now = datetime.now(UTC)
    run_id = uuid4()
    runs: dict[UUID, BenchmarkRunView] = {run_id: _make_run(run_id)}
    created: list[BenchmarkCreateRequest] = []
    synced: list[UUID] = []

    target_view = BenchmarkTargetView(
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
    user_defaults = BenchmarkUserDefaults(
        default_target="moodle-lab",
        mode=BenchmarkMode.MCP,
        engine=BenchmarkEngine.REST,
        provider=AIProviderName.OLLAMA,
        model="llama3.2-vision",
        execution=BenchmarkExecutionConfig(question_timeout_ms=25_000, exam_timeout_ms=300_000),
    )

    async def list_targets():
        return [target_view]

    async def create_bench(req: BenchmarkCreateRequest):
        created.append(req)
        new_id = uuid4()
        view = _make_run(new_id).model_copy(
            update={
                "quiz_id": req.quiz_id or "42",
                "mode": req.mode or BenchmarkMode.MCP,
                "provider": (req.provider or AIProviderName.OLLAMA).value,
                "model": req.model or "llama3.2-vision",
            }
        )
        runs[new_id] = view
        return view

    async def list_bench():
        return list(runs.values())

    async def get_bench(rid: UUID):
        return runs[rid]

    async def cancel_bench(rid: UUID, reason: str | None):
        return runs[rid]

    async def get_results(rid: UUID):
        return BenchmarkResultsResponse(run=runs[rid])

    async def compare(quiz_id: str | None):
        return BenchmarkCompareResponse(items=[])

    async def sync_grades(rid: UUID):
        synced.append(rid)
        return BenchmarkSyncGradesResponse(run_id=rid, job_id=uuid4(), status="QUEUED")

    async def get_defaults():
        return user_defaults

    ctrl = BenchmarkTelegramController(
        BenchmarkApiBridge(
            list_targets=list_targets,
            create_benchmark=create_bench,
            list_benchmarks=list_bench,
            get_benchmark=get_bench,
            cancel_benchmark=cancel_bench,
            get_results=get_results,
            compare=compare,
            sync_grades=sync_grades,
            get_defaults=get_defaults,
        )
    )

    # 1. URL ONLY -> auto-detected without saying "benchmark" & inherits user defaults!
    r1 = await ctrl.try_natural_language("https://lab.example.edu/mod/quiz/view.php?id=42")
    assert r1 is not None
    assert "Benchmark encolado desde enlace" in r1.text
    assert len(created) == 1
    assert created[0].moodle_url == "https://lab.example.edu/mod/quiz/view.php?id=42"
    assert created[0].mode is BenchmarkMode.MCP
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
    assert created[1].mode is BenchmarkMode.DIRECT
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

    ctrl_multi = BenchmarkTelegramController(
        BenchmarkApiBridge(
            list_targets=list_multi_targets,
            create_benchmark=create_bench,
            list_benchmarks=list_bench,
            get_benchmark=get_bench,
            cancel_benchmark=cancel_bench,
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
    cb_msg, cb_reply = await ctrl_multi.handle_callback("bench:sel:acct-a")
    assert "acct-a" in cb_msg
    assert cb_reply is not None
    assert created[-1].target == "acct-a"

    # 6. Manual auth notification formatting never leaks secrets and includes action hint
    from ponki_worker.benchmark.telegram_control import format_manual_auth_notification

    ma_text, ma_kb = format_manual_auth_notification(
        {
            "target": "acct-b",
            "status": "awaiting_manual_auth",
            "detail": "2FA requerido en Moodle",
        }
    )
    assert "Intervención manual requerida" in ma_text
    assert "acct-b" in ma_text
    assert ma_kb["inline_keyboard"][0][0]["callback_data"] == "bench:targets"

    # 7. Spanish multi-line Direct Mode + "Máximo N segundos por pregunta" + Moodle URL
    r_es = await ctrl.try_natural_language(
        "Ejecuta este examen con OpenCode.\n"
        "Modo directo.\n"
        "Máximo 5 segundos por pregunta.\n\n"
        "https://lab.example.edu/mod/quiz/view.php?id=42"
    )
    assert r_es is not None
    assert created[-1].mode is BenchmarkMode.DIRECT
    assert created[-1].provider is AIProviderName.OPENCODE
    assert created[-1].quiz_id == "42"
    assert created[-1].execution is not None
    assert created[-1].execution.question_timeout_ms == 5_000
