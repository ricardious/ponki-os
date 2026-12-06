from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from workers.local.tests.test_bot import BOT, NOW, OWNER, FakeTelegram

from ponki_contracts.jobs import ArtifactView, JobStatus, JobType, JobView
from ponki_worker.academic import SnapshotStore
from ponki_worker.agents.base import AgentOutput
from ponki_worker.approvals import ApprovalInbox, Approver, code, describe, load_admin_token
from ponki_worker.bot import Bot, BotStore
from ponki_worker.errors import ApiUnavailableError, ConfigurationError
from ponki_worker.executor import JobOutcome, Outcome
from ponki_worker.telegram import TelegramConfig, TelegramSender

SHA = "ab12cd34" + "0" * 56
ADMIN = "pka_" + "x" * 43


def job_view(job_id: UUID, *, status=JobStatus.WAITING_APPROVAL, sha=SHA) -> JobView:
    now = datetime.now(UTC)
    return JobView.model_validate(
        {
            "id": job_id,
            "type": JobType.AGENT_OPENCODE,
            "status": status,
            "payload": {"prompt": "p"},
            "result": {"summary": "Resumen del agente", "artifacts": []},
            "result_sha256": sha,
            "error": None,
            "required_capabilities": ["agent_opencode"],
            "scheduled_at": now,
            "deadline_at": None,
            "lease_expires_at": None,
            "priority": 0,
            "attempts": 1,
            "max_attempts": 1,
            "idempotency_key": None,
            "assigned_worker_id": None,
            "created_at": now - timedelta(minutes=5),
            "updated_at": now,
            "completed_at": None,
        }
    )


class FakeApi:
    def __init__(self, tmp_path) -> None:
        self.jobs: dict[UUID, JobView] = {}
        self.decisions: list[tuple[UUID, str, bool]] = []
        self.down = False
        self.dir = tmp_path / "artifacts"

    async def fetch(self, job_id):
        if self.down:
            raise ApiUnavailableError("API unreachable")
        files = [
            ArtifactView(
                id=uuid4(),
                job_id=job_id,
                name="notas.md",
                media_type="text/markdown",
                size_bytes=5,
                sha256="f" * 64,
                created_at=datetime.now(UTC),
            )
        ]
        return self.jobs[job_id], files

    async def decide(self, job_id, sha, approve):
        self.decisions.append((job_id, sha, approve))
        status = JobStatus.COMPLETED if approve else JobStatus.REJECTED
        self.jobs[job_id] = job_view(job_id, status=status)
        return self.jobs[job_id]

    async def waiting(self):
        return [j for j in self.jobs.values() if j.status is JobStatus.WAITING_APPROVAL]

    def approver(self):
        return Approver(self.fetch, self.decide, self.waiting, self.dir)


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
def api(tmp_path):
    return FakeApi(tmp_path)


@pytest.fixture
def make_bot(telegram, api, tmp_path):
    asked = []

    async def ask(prompt):
        asked.append(prompt)
        return AgentOutput(summary="ia")

    def make(*, approvals=True):
        sender = TelegramSender(
            TelegramConfig(token=SecretStr(BOT), chat_id=OWNER),
            transport=httpx.MockTransport(telegram.handle),
        )
        return Bot(
            sender,
            BotStore(tmp_path),
            SnapshotStore(tmp_path),
            ask,
            approver=api.approver() if approvals else None,
            inbox=ApprovalInbox(tmp_path),
            now=lambda: NOW,
        )

    make.asked = asked
    make.inbox = ApprovalInbox(tmp_path)
    return make


def outcome(job_id, status):
    return JobOutcome(job_id, Outcome.COMPLETED, ack_status=status)


def test_inbox_only_keeps_jobs_waiting(tmp_path):
    inbox = ApprovalInbox(tmp_path)
    waiting, done = uuid4(), uuid4()
    inbox.record(outcome(waiting, JobStatus.WAITING_APPROVAL))
    inbox.record(outcome(done, JobStatus.COMPLETED))
    assert inbox.pending() == [waiting]
    assert (inbox.directory / f"{waiting}.json").stat().st_mode & 0o077 == 0
    inbox.done(waiting)
    assert inbox.pending() == []


def test_admin_token_file(tmp_path):
    assert load_admin_token(tmp_path) is None
    path = tmp_path / "admin.token"
    path.write_text(ADMIN)
    path.chmod(0o644)
    with pytest.raises(ConfigurationError, match="private"):
        load_admin_token(tmp_path)
    path.chmod(0o600)
    assert load_admin_token(tmp_path).get_secret_value() == ADMIN
    path.write_text("pkw_not_admin")
    with pytest.raises(ConfigurationError):
        load_admin_token(tmp_path)


def test_description_is_bound_to_the_version(tmp_path):
    job_id = uuid4()
    text = describe(job_view(job_id), [], tmp_path)
    assert f"/aprobar {code(SHA)}" in text
    assert "Resumen del agente" in text
    assert "no entrega ni ejecuta nada" in text


async def test_announce_then_approve_exact_version(make_bot, telegram, api):
    job_id = uuid4()
    api.jobs[job_id] = job_view(job_id)
    make_bot.inbox.record(outcome(job_id, JobStatus.WAITING_APPROVAL))
    bot = make_bot()
    await bot.poll_once(wait=0)
    (announcement,) = telegram.sent
    assert f"/aprobar {code(SHA)}" in announcement
    assert "notas.md" in announcement
    assert "NO COINCIDE EN LA PC" in announcement  # the local copy is missing
    assert make_bot.inbox.pending() == []
    telegram.message(f"/aprobar {code(SHA).upper()}")
    await bot.poll_once(wait=0)
    assert api.decisions == [(job_id, SHA, True)]
    assert "✅ Aprobado" in telegram.sent[-1]
    assert make_bot.asked == []  # the agent never takes part
    telegram.message(f"/aprobar {code(SHA)}")  # the code is used up
    await bot.poll_once(wait=0)
    assert len(api.decisions) == 1
    assert "ningún resultado pendiente" in telegram.sent[-1]


async def test_changed_result_is_not_approved(make_bot, telegram, api):
    job_id = uuid4()
    api.jobs[job_id] = job_view(job_id)
    telegram.message("/pendientes")
    bot = make_bot()
    await bot.poll_once(wait=0)
    assert f"/rechazar {code(SHA)}" in telegram.sent[-1]
    api.jobs[job_id] = job_view(job_id, sha="99" * 32)  # a new version meanwhile
    telegram.message(f"/rechazar {code(SHA)}")
    await bot.poll_once(wait=0)
    assert api.decisions == []
    assert "cambió" in telegram.sent[-1]


async def test_unknown_codes_and_others_cannot_approve(make_bot, telegram, api):
    job_id = uuid4()
    api.jobs[job_id] = job_view(job_id)
    bot = make_bot()
    telegram.message("/pendientes")
    await bot.poll_once(wait=0)
    telegram.message(f"/aprobar {code(SHA)}", sender=7, chat=7)  # someone else
    telegram.message("/aprobar 00000000")
    telegram.message("aprueba el trabajo pendiente por favor")  # goes to the agent only
    await bot.poll_once(wait=0)
    assert api.decisions == []
    assert "ningún resultado pendiente" in telegram.sent[1]
    assert telegram.sent[2] == "ia"


async def test_api_down_keeps_the_announcement(make_bot, telegram, api):
    job_id = uuid4()
    api.jobs[job_id] = job_view(job_id)
    api.down = True
    make_bot.inbox.record(outcome(job_id, JobStatus.WAITING_APPROVAL))
    bot = make_bot()
    await bot.poll_once(wait=0)
    assert telegram.sent == []
    assert make_bot.inbox.pending() == [job_id]
    api.down = False
    await bot.poll_once(wait=0)
    assert len(telegram.sent) == 1


async def test_disabled_without_admin_token(make_bot, telegram, api):
    telegram.message("/pendientes")
    await make_bot(approvals=False).poll_once(wait=0)
    assert "no están activadas" in telegram.sent[0]


def test_describe_html_escapes_untrusted_text_and_formats_size(tmp_path):
    job_id = uuid4()
    job = job_view(job_id)
    job = job.model_copy(
        update={"result": {"summary": "Revisar <script> & **ok**", "artifacts": []}}
    )
    artifact = ArtifactView(
        id=uuid4(),
        job_id=job_id,
        name="informe_<1>.pdf",
        media_type="application/pdf",
        size_bytes=14_238,
        sha256="f" * 64,
        created_at=datetime.now(UTC),
    )
    rendered = describe(job, [artifact], tmp_path, html=True)
    assert "<script>" not in rendered
    assert "&lt;script&gt; &amp; <b>ok</b>" in rendered
    assert "<code>informe_&lt;1&gt;.pdf</code>" in rendered
    assert "13.9 KB" in rendered
    assert f"<code>/aprobar {code(SHA)}</code>" in rendered
