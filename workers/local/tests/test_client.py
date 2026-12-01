from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from ponki_contracts.errors import ErrorCode, LeaseLostReason
from ponki_contracts.jobs import JobClaimRequest, JobHeartbeatRequest, JobType
from ponki_contracts.workers import WorkerHeartbeatRequest
from ponki_worker.client import PonkiClient
from ponki_worker.errors import (
    ApiError,
    ApiUnavailableError,
    LeaseLostError,
    ProtocolError,
    UnsupportedClaimedJobError,
)


def worker_client(api, transport=None) -> PonkiClient:
    return PonkiClient(api.url, SecretStr(api.worker_token), transport=transport or api.transport())


async def test_requests_follow_contract_routes_and_auth(api):
    async with worker_client(api) as client:
        await client.health()
        resp = await client.worker_heartbeat(api.worker_id, WorkerHeartbeatRequest(running_jobs=0))
    assert resp.poll_interval_seconds == api.poll_interval
    health, hb = api.calls
    assert "Authorization" not in health.headers  # public route: no credential sent
    assert hb.url.path == f"/api/v1/workers/{api.worker_id}/heartbeat"
    assert hb.headers["Authorization"] == f"Bearer {api.worker_token}"
    assert hb.headers["X-Request-ID"]


async def test_claim_returns_typed_job(api):
    job_id = api.add_job(payload={"message": "hi"})
    async with worker_client(api) as client:
        resp = await client.claim(JobClaimRequest(job_types=[JobType.ECHO]))
    assert resp.job is not None
    assert resp.job.id == job_id
    assert resp.job.type is JobType.ECHO
    assert api.calls_to("job_claim")[0].body == {"job_types": ["echo"]}


async def test_error_envelope_is_parsed(api):
    api.fail_next("job_claim", status=429, retry_after=7)
    async with worker_client(api) as client:
        with pytest.raises(ApiError) as info:
            await client.claim(JobClaimRequest())
    err = info.value
    assert err.code == ErrorCode.RATE_LIMITED
    assert err.retryable
    assert err.retry_after == 7
    assert err.request_id == "req-fake"


async def test_lease_lost_carries_reason(api):
    job_id = api.add_job()
    async with worker_client(api) as client:
        claimed = (await client.claim(JobClaimRequest())).job
        api.cancel(job_id)
        with pytest.raises(LeaseLostError) as info:
            await client.job_heartbeat(job_id, JobHeartbeatRequest(lease_token=claimed.lease.token))
    assert info.value.lease_reason is LeaseLostReason.CANCELLED
    assert info.value.cancelled
    assert not info.value.retryable


async def test_wrong_role_is_auth_failure(api):
    async with PonkiClient(api.url, SecretStr(api.worker_token), transport=api.transport()) as c:
        with pytest.raises(ApiError) as info:
            await c.list_jobs()
    assert info.value.status_code == 403
    assert info.value.is_auth_failure


async def test_missing_token_never_sends_request(api):
    async with PonkiClient(api.url, None, transport=api.transport()) as client:
        with pytest.raises(ApiError) as info:
            await client.status()
    assert info.value.code == ErrorCode.UNAUTHENTICATED
    assert api.calls == []


async def test_transport_error_is_retryable_and_hides_details(api):
    api.fail_next("job_claim", exc=httpx.ConnectError)
    async with worker_client(api) as client:
        with pytest.raises(ApiUnavailableError) as info:
            await client.claim(JobClaimRequest())
    assert info.value.retryable
    assert api.worker_token not in str(info.value)


async def test_non_envelope_5xx_is_retryable():
    transport = httpx.MockTransport(lambda r: httpx.Response(502, text="bad gateway"))
    async with PonkiClient("https://x.test", None, transport=transport) as client:
        with pytest.raises(ApiError) as info:
            await client.health()
    assert info.value.status_code == 502
    assert info.value.retryable


async def test_contract_mismatch_is_protocol_error():
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "weird"}))
    async with PonkiClient("https://x.test", None, transport=transport) as client:
        with pytest.raises(ProtocolError):
            await client.health()


async def test_redirects_are_not_followed():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(307, headers={"Location": "https://evil.test/steal"})

    token = SecretStr("pkw_" + "C" * 43)
    async with PonkiClient("https://x.test", token, transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(ApiError):
            await c.claim(JobClaimRequest())
    assert seen == ["https://x.test/api/v1/jobs/claim"]


async def test_unknown_job_type_in_claim_is_rejected_not_parsed(api):
    api.respect_job_types = False
    job_id = api.add_job(job_type="shell", payload={"cmd": "rm -rf /"})
    async with worker_client(api) as client:
        with pytest.raises(UnsupportedClaimedJobError) as info:
            await client.claim(JobClaimRequest(job_types=[JobType.ECHO]))
    assert info.value.job_id == job_id
    assert info.value.job_type == "shell"


async def test_job_create_accepts_idempotent_replay_200(api):
    from ponki_contracts.jobs import JobCreateRequest

    admin = PonkiClient(api.url, SecretStr(api.admin_token), transport=api.transport())
    req = JobCreateRequest(type=JobType.ECHO, payload={"message": "x"}, idempotency_key="k1")
    async with admin:
        first = await admin.create_job(req)
        second = await admin.create_job(req)
        fetched = await admin.get_job(first.id)
        with pytest.raises(ApiError) as info:
            await admin.get_job(uuid4())
    assert first.id == second.id == fetched.id
    assert info.value.code == ErrorCode.NOT_FOUND


async def test_malformed_claim_with_known_type_is_protocol_error():
    body = {
        "job": {
            "id": "6f1c1c5e-9d1b-4a57-a0f4-6a2b8a8f1e10",
            "type": "echo",
            "lease": {"token": "0b0f5a8e-2f0e-4c64-bb43-0d1b7b0b7f21"},
        },
        "retry_after_seconds": 0,
    }
    transport = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    token = SecretStr("pkw_" + "C" * 43)
    async with PonkiClient("https://x.test", token, transport=transport) as client:
        with pytest.raises(ProtocolError):
            await client.claim(JobClaimRequest())
