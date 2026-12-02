import uuid

import pytest

from ponki_api.security.tokens import hash_token
from ponki_contracts.workers import WORKER_ONLINE_WINDOW_SECONDS, WorkerRegisterResponse

REGISTER = "/api/v1/workers/register"


def test_register_returns_token_once_and_stores_only_hash(client, admin, store, settings):
    resp = client.post(REGISTER, json={"name": "laptop", "capabilities": ["echo"]}, headers=admin)
    assert resp.status_code == 201
    body = WorkerRegisterResponse.model_validate(resp.json())
    assert body.token.startswith("pkw_")
    assert body.worker.capabilities == ["echo"]
    assert body.worker.online is False
    assert body.token not in store.tokens
    assert hash_token(body.token, settings.pepper_bytes) in store.tokens
    # The returned token authenticates as that worker.
    hb = client.post(
        f"/api/v1/workers/{body.worker.id}/heartbeat",
        json={},
        headers={"Authorization": f"Bearer {body.token}"},
    )
    assert hb.status_code == 200
    # Listing never includes token material.
    listing = client.get("/api/v1/workers", headers=admin)
    assert body.token not in listing.text
    assert "token" not in listing.json()["items"][0]


def test_register_ttl_is_applied(client, admin, store):
    resp = client.post(
        REGISTER, json={"name": "w1", "capabilities": ["echo"], "token_ttl_days": 7}, headers=admin
    )
    expires = resp.json()["token_expires_at"]
    assert expires.startswith("2026-12-08")


@pytest.mark.parametrize(
    "body",
    [
        {"name": "w", "capabilities": []},
        {"name": "w", "capabilities": ["shell"]},
        {"name": "w", "capabilities": ["echo", "echo"]},
        {"name": "", "capabilities": ["echo"]},
        {"name": "w;rm -rf", "capabilities": ["echo"]},
        {"name": "w", "capabilities": ["echo"], "token_ttl_days": 366},
        {"name": "w", "capabilities": ["echo"], "user_id": str(uuid.uuid4())},
    ],
)
def test_register_rejects_invalid_requests(client, admin, body):
    resp = client.post(REGISTER, json=body, headers=admin)
    assert resp.status_code == 422
    err = resp.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert err["details"]


def test_list_is_scoped_to_admin_user_and_derives_online(
    client, admin, store, make_worker, other_user_id
):
    mine = make_worker()
    make_worker(user_id=other_user_id)
    client.post(f"/api/v1/workers/{mine.id}/heartbeat", json={}, headers=mine.headers)
    items = client.get("/api/v1/workers", headers=admin).json()["items"]
    assert [i["id"] for i in items] == [str(mine.id)]
    assert items[0]["online"] is True
    store.advance(WORKER_ONLINE_WINDOW_SECONDS + 1)
    assert client.get("/api/v1/workers", headers=admin).json()["items"][0]["online"] is False


def test_heartbeat_self_only(client, worker, make_worker, store):
    resp = client.post(
        f"/api/v1/workers/{worker.id}/heartbeat",
        json={"agent_version": "0.1.0", "running_jobs": 1},
        headers=worker.headers,
    )
    assert resp.status_code == 200
    assert resp.json()["poll_interval_seconds"] == 15
    assert store.workers[worker.id].last_heartbeat == store.now

    other = make_worker()
    resp = client.post(f"/api/v1/workers/{other.id}/heartbeat", json={}, headers=worker.headers)
    assert resp.status_code == 403
    assert store.workers[other.id].last_heartbeat is None

    resp = client.post("/api/v1/workers/not-a-uuid/heartbeat", json={}, headers=worker.headers)
    assert resp.status_code == 403


def test_heartbeat_rejects_unknown_fields(client, worker):
    resp = client.post(
        f"/api/v1/workers/{worker.id}/heartbeat", json={"worker_id": "x"}, headers=worker.headers
    )
    assert resp.status_code == 422


def test_status_reports_counts(client, admin, worker, create_echo):
    create_echo()
    client.post(f"/api/v1/workers/{worker.id}/heartbeat", json={}, headers=worker.headers)
    body = client.get("/api/v1/status", headers=admin).json()
    assert body["database"] == "ok"
    assert body["workers_online"] == 1
    assert body["jobs_by_status"]["QUEUED"] == 1
    assert set(body["jobs_by_status"]) == {
        "QUEUED",
        "RUNNING",
        "WAITING_APPROVAL",
        "COMPLETED",
        "REJECTED",
        "FAILED",
        "CANCELLED",
    }
    assert body["api_version"] == "v1"


def test_status_when_database_down(client, admin, store):
    store.db_up = False
    resp = client.get("/api/v1/status", headers=admin)
    assert resp.status_code == 200
    assert resp.json()["database"] == "unavailable"
    assert client.get("/api/v1/workers", headers=admin).status_code == 503
