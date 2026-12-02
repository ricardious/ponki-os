import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr

from ponki_contracts.jobs import EchoPayload, EchoResult, JobClaimRequest, JobType
from ponki_contracts.lifecycle import JobStatus
from ponki_worker.client import PonkiClient
from ponki_worker.executor import JobExecutor, Outcome
from ponki_worker.handlers import (
    HandlerFailedError,
    HandlerRegistry,
    JobContext,
    LocalHandler,
    default_registry,
)


@pytest.fixture
async def client(api):
    async with PonkiClient(api.url, SecretStr(api.worker_token), transport=api.transport()) as c:
        yield c


async def claim(client):
    resp = await client.claim(JobClaimRequest(job_types=[JobType.ECHO]))
    assert resp.job is not None
    return resp.job, resp.server_time


def registry_with(fn, timeout=None) -> HandlerRegistry:
    return HandlerRegistry([LocalHandler(JobType.ECHO, fn, timeout_seconds=timeout)])


def slow_echo(seconds: float, started: asyncio.Event | None = None):
    async def run(payload: EchoPayload, ctx: JobContext) -> EchoResult:
        if started:
            started.set()
        deadline = asyncio.get_running_loop().time() + seconds
        while asyncio.get_running_loop().time() < deadline:
            await ctx.checkpoint()
            await asyncio.sleep(0.01)
        return EchoResult(message=payload.message)

    return run


async def test_echo_job_completes_and_result_is_stored(api, client, fast_config):
    job_id = api.add_job(payload={"message": "hola mundo"})
    job, server_time = await claim(client)
    outcome = await JobExecutor(client, default_registry(), fast_config).execute(job, server_time)
    assert outcome.outcome is Outcome.COMPLETED
    assert outcome.ack_status is JobStatus.COMPLETED
    assert api.jobs[job_id].status == "COMPLETED"
    assert api.jobs[job_id].result == {"message": "hola mundo"}


async def test_invalid_payload_is_failed_without_running_handler(api, client, fast_config):
    ran = False

    async def never(payload, ctx):
        nonlocal ran
        ran = True
        return EchoResult(message="x")

    job_id = api.add_job(payload={"message": "", "extra": "nope"})
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(never), fast_config).execute(job, st)
    assert not ran
    assert outcome.outcome is Outcome.FAILED
    assert outcome.error_code == "invalid_payload"
    assert api.jobs[job_id].status == "FAILED"  # non-retryable
    assert api.jobs[job_id].error["retryable"] is False


async def test_handler_exception_is_reported_retryable_without_details(api, client, fast_config):
    async def boom(payload, ctx):
        raise RuntimeError("secret detail pkw_" + "X" * 43)

    job_id = api.add_job()
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(boom), fast_config).execute(job, st)
    assert outcome.error_code == "handler_error"
    err = api.jobs[job_id].error
    assert err["retryable"] is True
    assert "secret" not in err["message"]
    assert api.jobs[job_id].status == "QUEUED"  # server re-queued it


async def test_invalid_result_is_not_completed(api, client, fast_config):
    async def bad(payload, ctx):
        return EchoPayload.model_construct(message="")  # bypasses validation

    job_id = api.add_job()
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(bad), fast_config).execute(job, st)
    assert outcome.error_code == "invalid_result"
    assert api.jobs[job_id].status == "FAILED"


async def test_timeout_stops_handler_and_reports(api, client, fast_config):
    cancelled = asyncio.Event()

    async def hang(payload, ctx):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return EchoResult(message="late")

    job_id = api.add_job()
    job, st = await claim(client)
    config = replace(fast_config, job_timeout_seconds=0.2)
    outcome = await JobExecutor(client, registry_with(hang), config).execute(job, st)
    assert cancelled.is_set()
    assert outcome.error_code == "timeout"
    assert api.jobs[job_id].error["code"] == "timeout"
    assert api.jobs[job_id].result is None


async def test_handler_timeout_is_bounded_by_job_deadline(api, client, fast_config):
    job_id = api.add_job(deadline_at=datetime.now(UTC) + timedelta(seconds=0.2))
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(slow_echo(5)), fast_config).execute(job, st)
    assert outcome.error_code == "timeout"
    assert api.jobs[job_id].status != "COMPLETED"


async def test_expired_deadline_is_not_executed(api, client, fast_config):
    api.add_job(deadline_at=datetime.now(UTC) - timedelta(seconds=1))
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(slow_echo(5)), fast_config).execute(job, st)
    assert outcome.error_code == "deadline_exceeded"


async def test_lease_is_renewed_while_long_job_runs(api, client, fast_config):
    api.lease_seconds = 0.3
    job_id = api.add_job()
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(slow_echo(1.0)), fast_config).execute(job, st)
    assert outcome.outcome is Outcome.COMPLETED
    assert api.jobs[job_id].heartbeats >= 3
    assert api.jobs[job_id].status == "COMPLETED"


async def test_cancellation_stops_job_cooperatively(api, client, fast_config):
    api.lease_seconds = 0.3
    started = asyncio.Event()
    job_id = api.add_job()
    job, st = await claim(client)
    executor = JobExecutor(client, registry_with(slow_echo(5, started)), fast_config)
    task = asyncio.create_task(executor.execute(job, st))
    await started.wait()
    api.cancel(job_id)
    outcome = await asyncio.wait_for(task, 2)
    assert outcome.outcome is Outcome.ABANDONED
    assert outcome.reason == "cancelled"
    assert api.calls_to("job_complete") == []
    assert api.calls_to("job_fail") == []
    assert api.jobs[job_id].status == "CANCELLED"


async def test_lease_expiring_during_disconnection_abandons_job(api, client, fast_config):
    api.lease_seconds = 0.3
    api.fail_next("job_heartbeat", times=100, exc=httpx.ConnectError)
    job_id = api.add_job()
    job, st = await claim(client)
    executor = JobExecutor(client, registry_with(slow_echo(5)), fast_config)
    outcome = await asyncio.wait_for(executor.execute(job, st), 2)
    assert outcome.outcome is Outcome.ABANDONED
    assert outcome.reason == "expired_locally"
    assert api.calls_to("job_complete") == []
    assert api.jobs[job_id].result is None


async def test_report_is_retried_on_transient_errors(api, client, fast_config):
    api.fail_next("job_complete", times=2, status=503)
    api.fail_next("job_complete", times=1, exc=httpx.ReadTimeout)
    job_id = api.add_job()
    job, st = await claim(client)
    outcome = await JobExecutor(client, default_registry(), fast_config).execute(job, st)
    assert outcome.outcome is Outcome.COMPLETED
    assert len(api.calls_to("job_complete")) == 4
    assert api.jobs[job_id].status == "COMPLETED"


async def test_lost_response_replay_is_idempotent(api, client, fast_config):
    """A complete delivered but whose response was lost is replayed and acked again."""
    job_id = api.add_job()
    job, st = await claim(client)
    original = api.handle

    first = True

    def drop_first_complete_response(request: httpx.Request) -> httpx.Response:
        nonlocal first
        response = original(request)
        if request.url.path.endswith("/complete") and first:
            first = False
            raise httpx.ReadError("connection reset", request=request)
        return response

    api.handle = drop_first_complete_response  # type: ignore[method-assign]
    async with PonkiClient(
        api.url, SecretStr(api.worker_token), transport=httpx.MockTransport(api.handle)
    ) as c2:
        outcome = await JobExecutor(c2, default_registry(), fast_config).execute(job, st)
    assert outcome.outcome is Outcome.COMPLETED
    assert api.jobs[job_id].status == "COMPLETED"


async def test_stale_lease_result_is_rejected_and_discarded(api, client, fast_config):
    job_id = api.add_job()
    job, st = await claim(client)
    api.supersede(job_id)
    outcome = await JobExecutor(client, default_registry(), fast_config).execute(job, st)
    assert outcome.outcome is Outcome.ABANDONED
    assert outcome.reason == "superseded"
    assert api.jobs[job_id].result is None


async def test_shutdown_releases_job_for_retry(api, client, fast_config):
    started = asyncio.Event()
    job_id = api.add_job()
    job, st = await claim(client)
    executor = JobExecutor(client, registry_with(slow_echo(5, started)), fast_config)
    task = asyncio.create_task(executor.execute(job, st))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert api.jobs[job_id].error["code"] == "worker_shutdown"
    assert api.jobs[job_id].status == "QUEUED"


async def test_coded_handler_failure_is_reported_as_is(api, client, fast_config):
    async def failing(payload, ctx):
        raise HandlerFailedError("agent_failed", "safe text")

    job_id = api.add_job()
    job, st = await claim(client)
    outcome = await JobExecutor(client, registry_with(failing), fast_config).execute(job, st)
    assert outcome.error_code == "agent_failed"
    assert api.jobs[job_id].error == {
        "code": "agent_failed",
        "message": "safe text",
        "retryable": False,
    }


async def test_payload_timeout_replaces_the_worker_default(api, client, fast_config):
    api.add_job()
    job, st = await claim(client)
    config = replace(fast_config, job_timeout_seconds=0.02)
    handler = LocalHandler(JobType.ECHO, slow_echo(0.1), timeout_for=lambda payload: 5.0)
    outcome = await JobExecutor(client, HandlerRegistry([handler]), config).execute(job, st)
    assert outcome.outcome is Outcome.COMPLETED
