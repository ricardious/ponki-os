"""Job endpoints: creation, idempotency, queries, claim and the lease protocol."""

import uuid

import pytest

from ponki_contracts.jobs import JobClaimResponse, JobView

JOBS = "/api/v1/jobs"
CLAIM = "/api/v1/jobs/claim"


def claim(client, worker, **body):
    resp = client.post(CLAIM, json=body, headers=worker.headers)
    assert resp.status_code == 200, resp.text
    return JobClaimResponse.model_validate(resp.json())


def lease_call(client, worker, job_id, action, token, **extra):
    return client.post(
        f"{JOBS}/{job_id}/{action}",
        json={"lease_token": str(token), **extra},
        headers=worker.headers,
    )


# ---------------------------------------------------------------- create / read


def test_create_returns_201_view_without_lease_token(client, admin, store, settings):
    resp = client.post(JOBS, json={"type": "echo", "payload": {"message": " hi "}}, headers=admin)
    assert resp.status_code == 201
    view = JobView.model_validate(resp.json())
    assert view.status == "QUEUED"
    assert view.payload == {"message": "hi"}  # normalised by the contract
    assert view.required_capabilities == ["echo"]
    assert view.priority == 50
    assert view.max_attempts == 3
    assert "lease_token" not in resp.json()
    assert store.jobs[view.id].user_id == settings.admin_user_id


def test_idempotent_replay_and_conflict(client, admin):
    body = {"type": "echo", "payload": {"message": "a"}, "idempotency_key": "k-1"}
    first = client.post(JOBS, json=body, headers=admin)
    again = client.post(JOBS, json=body, headers=admin)
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"]
    conflict = client.post(JOBS, json=body | {"payload": {"message": "b"}}, headers=admin)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"


@pytest.mark.parametrize(
    "body",
    [
        {"type": "shell", "payload": {"cmd": "ls"}},
        {"type": "echo", "payload": {}},
        {"type": "echo", "payload": {"message": "x", "extra": 1}},
        {"type": "echo", "payload": {"message": "x" * 4097}},
        {"type": "echo", "payload": {"message": "x"}, "priority": 101},
        {"type": "echo", "payload": {"message": "x"}, "max_attempts": 0},
        {"type": "echo", "payload": {"message": "x"}, "idempotency_key": "bad key"},
        {"type": "echo", "payload": {"message": "x"}, "scheduled_at": "2026-12-01T10:00:00"},
        {
            "type": "echo",
            "payload": {"message": "x"},
            "scheduled_at": "2026-12-02T10:00:00Z",
            "deadline_at": "2026-12-02T09:00:00Z",
        },
        {"type": "echo", "payload": {"message": "x"}, "user_id": str(uuid.uuid4())},
    ],
)
def test_create_rejects_invalid(client, admin, body, store):
    resp = client.post(JOBS, json=body, headers=admin)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
    assert not store.jobs


def test_get_and_foreign_job_is_404(client, admin, create_echo, store, other_user_id):
    job = create_echo()
    assert client.get(f"{JOBS}/{job['id']}", headers=admin).json()["id"] == job["id"]
    assert client.get(f"{JOBS}/{uuid.uuid4()}", headers=admin).status_code == 404
    from dataclasses import replace

    store.jobs[uuid.UUID(job["id"])] = replace(
        store.jobs[uuid.UUID(job["id"])], user_id=other_user_id
    )
    resp = client.get(f"{JOBS}/{job['id']}", headers=admin)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert client.get(f"{JOBS}/not-a-uuid", headers=admin).status_code == 422


def test_list_filters_and_paginates(client, admin, create_echo, store):
    for i in range(3):
        create_echo(f"m{i}")
        store.advance(1)
    page = client.get(JOBS, params={"limit": 2}, headers=admin).json()
    assert [j["payload"]["message"] for j in page["items"]] == ["m2", "m1"]
    nxt = client.get(JOBS, params={"limit": 2, "cursor": page["next_cursor"]}, headers=admin)
    assert [j["payload"]["message"] for j in nxt.json()["items"]] == ["m0"]
    assert client.get(JOBS, params={"status": "RUNNING"}, headers=admin).json()["items"] == []
    for bad in ({"limit": 0}, {"limit": 101}, {"status": "PENDING"}, {"cursor": ""}):
        assert client.get(JOBS, params=bad, headers=admin).status_code == 422


# ---------------------------------------------------------------- claim


def test_claim_empty_returns_null_and_poll_hint(client, worker, store):
    resp = claim(client, worker)
    assert resp.job is None
    assert resp.retry_after_seconds == 15
    assert store.recover_calls == 1


def test_claim_grants_lease_to_holder_only(client, admin, worker, create_echo):
    job = create_echo()
    resp = claim(client, worker)
    assert resp.job is not None
    assert str(resp.job.id) == job["id"]
    assert resp.job.attempt == 1
    assert resp.job.lease.heartbeat_interval_seconds == 40
    view = client.get(f"{JOBS}/{job['id']}", headers=admin)
    assert view.json()["status"] == "RUNNING"
    assert view.json()["assigned_worker_id"] == str(worker.id)
    assert str(resp.job.lease.token) not in view.text
    # A second worker gets nothing while the lease is valid.
    assert claim(client, worker).job is None


def test_claim_is_scoped_to_worker_user(client, create_echo, make_worker, other_user_id):
    create_echo()
    foreign = make_worker(user_id=other_user_id)
    assert claim(client, foreign).job is None


def test_claim_rejects_unknown_types_and_identity_fields(client, worker):
    for body in ({"job_types": ["shell"]}, {"job_types": []}, {"worker_id": str(uuid.uuid4())}):
        assert client.post(CLAIM, json=body, headers=worker.headers).status_code == 422


def test_claim_narrowing_never_widens_capabilities(client, create_echo, make_worker):
    create_echo()
    no_caps = make_worker(capabilities=frozenset())
    assert claim(client, no_caps, job_types=["echo"]).job is None


# ---------------------------------------------------------------- lease protocol


@pytest.fixture
def running(client, worker, create_echo):
    create_echo("ping")
    job = claim(client, worker).job
    assert job is not None
    return job


def test_heartbeat_renews_lease(client, worker, running, store):
    store.advance(60)
    resp = lease_call(client, worker, running.id, "heartbeat", running.lease.token)
    assert resp.status_code == 200
    assert resp.json()["lease_expires_at"].startswith("2026-12-01T12:03:00")


def test_complete_validates_result_and_is_idempotent(client, admin, worker, running):
    bad = lease_call(client, worker, running.id, "complete", running.lease.token, result={})
    assert bad.status_code == 422
    assert bad.json()["error"]["details"][0]["field"].startswith("body.result")

    ok = lease_call(
        client, worker, running.id, "complete", running.lease.token, result={"message": "ping"}
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "COMPLETED"
    replay = lease_call(
        client, worker, running.id, "complete", running.lease.token, result={"message": "ping"}
    )
    assert replay.status_code == 200
    assert replay.json() == ok.json()

    view = client.get(f"{JOBS}/{running.id}", headers=admin).json()
    assert view["result"] == {"message": "ping"}
    assert view["lease_expires_at"] is None


def test_other_worker_cannot_touch_job(client, worker, make_worker, running, store):
    intruder = make_worker()
    for action, extra in (
        ("heartbeat", {}),
        ("complete", {"result": {"message": "pwned"}}),
        ("fail", {"error": {"code": "x", "message": "m", "retryable": False}}),
    ):
        resp = lease_call(client, intruder, running.id, action, running.lease.token, **extra)
        assert resp.status_code == 409, action
        err = resp.json()["error"]
        assert err["code"] == "LEASE_LOST"
        assert err["details"][0]["reason"] == "not_owner"
    assert store.jobs[running.id].status == "RUNNING"
    assert store.jobs[running.id].result is None


def test_worker_of_other_user_gets_404(client, make_worker, running, other_user_id):
    foreign = make_worker(user_id=other_user_id)
    resp = lease_call(client, foreign, running.id, "heartbeat", running.lease.token)
    assert resp.status_code == 404


def test_wrong_lease_token_is_rejected(client, worker, running):
    resp = lease_call(client, worker, running.id, "heartbeat", uuid.uuid4())
    assert resp.status_code == 409
    assert resp.json()["error"]["details"][0]["reason"] == "superseded"


def test_expired_lease_is_rejected_and_job_reclaimed(client, worker, make_worker, running, store):
    store.advance(121)
    resp = lease_call(
        client, worker, running.id, "complete", running.lease.token, result={"message": "late"}
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["details"][0]["reason"] == "expired"
    # Recovery (run before claim) re-queues it; a new holder gets a new lease.
    other = make_worker()
    again = claim(client, other).job
    assert again is not None
    assert again.id == running.id
    assert again.attempt == 2
    assert again.lease.token != running.lease.token
    stale = lease_call(client, worker, running.id, "heartbeat", running.lease.token)
    assert stale.status_code == 409


def test_cancel_invalidates_lease(client, admin, worker, running):
    resp = client.post(f"{JOBS}/{running.id}/cancel", json={"reason": "stop"}, headers=admin)
    assert resp.status_code == 200
    assert resp.json()["status"] == "CANCELLED"
    hb = lease_call(client, worker, running.id, "heartbeat", running.lease.token)
    assert hb.status_code == 409
    assert hb.json()["error"]["details"][0]["reason"] == "cancelled"
    again = client.post(f"{JOBS}/{running.id}/cancel", headers=admin)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "INVALID_TRANSITION"


def test_cancel_without_body_and_unknown_job(client, admin, create_echo):
    job = create_echo()
    assert client.post(f"{JOBS}/{job['id']}/cancel", headers=admin).status_code == 200
    assert client.post(f"{JOBS}/{uuid.uuid4()}/cancel", headers=admin).status_code == 404
    bad = client.post(f"{JOBS}/{job['id']}/cancel", json={"reason": "x" * 501}, headers=admin)
    assert bad.status_code == 422


def test_fail_retryable_requeues_with_backoff(client, worker, running, store):
    err = {"code": "flaky", "message": "temporary", "retryable": True}
    resp = lease_call(client, worker, running.id, "fail", running.lease.token, error=err)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "QUEUED"
    assert body["attempts"] == 1
    assert body["next_attempt_at"].startswith("2026-12-01T12:00:30")
    replay = lease_call(client, worker, running.id, "fail", running.lease.token, error=err)
    assert replay.json() == body


def test_fail_non_retryable_is_final(client, admin, worker, running):
    err = {"code": "bad_input", "message": "nope", "retryable": False}
    resp = lease_call(client, worker, running.id, "fail", running.lease.token, error=err)
    assert resp.json()["status"] == "FAILED"
    assert resp.json()["next_attempt_at"] is None
    view = client.get(f"{JOBS}/{running.id}", headers=admin).json()
    assert view["error"] == err


@pytest.mark.parametrize(
    "error",
    [
        {"code": "Bad Code", "message": "m", "retryable": True},
        {"code": "x", "message": "m" * 2001, "retryable": True},
        {"code": "x", "message": "m"},
        {"code": "x", "message": "m", "retryable": True, "trace": "..."},
    ],
)
def test_fail_rejects_invalid_error(client, worker, running, error):
    resp = lease_call(client, worker, running.id, "fail", running.lease.token, error=error)
    assert resp.status_code == 422


def test_lease_routes_reject_missing_or_bad_token(client, worker, running):
    resp = client.post(f"{JOBS}/{running.id}/heartbeat", json={}, headers=worker.headers)
    assert resp.status_code == 422
    resp = client.post(
        f"{JOBS}/{running.id}/heartbeat", json={"lease_token": "nope"}, headers=worker.headers
    )
    assert resp.status_code == 422


def test_end_to_end_echo(client, admin, worker):
    created = client.post(
        JOBS, json={"type": "echo", "payload": {"message": "hola"}}, headers=admin
    ).json()
    job = claim(client, worker).job
    assert job is not None
    assert job.payload == {"message": "hola"}
    lease_call(client, worker, job.id, "heartbeat", job.lease.token)
    lease_call(client, worker, job.id, "complete", job.lease.token, result=job.payload)
    final = client.get(f"{JOBS}/{created['id']}", headers=admin).json()
    assert final["status"] == "COMPLETED"
    assert final["result"] == {"message": "hola"}
    assert final["attempts"] == 1
