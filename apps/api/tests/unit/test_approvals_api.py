import uuid

import pytest

from ponki_contracts.jobs import Capability

RESULT = {
    "summary": "done",
    "duration_ms": 10,
    "artifacts": [
        {"name": "out.md", "media_type": "text/markdown", "size_bytes": 3, "sha256": "a" * 64}
    ],
}


@pytest.fixture
def finished(client, admin, make_worker):
    """Create, claim and complete an agent job; returns its admin view."""

    def run(**payload):
        body = {"type": "agent_codex", "payload": {"prompt": "p"} | payload}
        job = client.post("/api/v1/jobs", json=body, headers=admin).json()
        worker = make_worker(capabilities=frozenset({Capability.AGENT_CODEX}))
        claimed = client.post("/api/v1/jobs/claim", json={}, headers=worker.headers).json()["job"]
        done = {"lease_token": claimed["lease"]["token"], "result": RESULT}
        resp = client.post(f"/api/v1/jobs/{job['id']}/complete", json=done, headers=worker.headers)
        assert resp.status_code == 200, resp.text
        return client.get(f"/api/v1/jobs/{job['id']}", headers=admin).json()

    return run


def decide(client, headers, job, verb, sha=None):
    body = {"subject_sha256": sha or job["result_sha256"]}
    return client.post(f"/api/v1/jobs/{job['id']}/{verb}", json=body, headers=headers)


def test_echo_worker_never_receives_agent_jobs(client, admin, worker):
    body = {"type": "agent_codex", "payload": {"prompt": "p"}}
    assert client.post("/api/v1/jobs", json=body, headers=admin).status_code == 201
    assert client.post("/api/v1/jobs/claim", json={}, headers=worker.headers).json()["job"] is None


@pytest.mark.parametrize(("verb", "status"), [("approve", "COMPLETED"), ("reject", "REJECTED")])
def test_decision_moves_job_and_is_idempotent(client, admin, finished, verb, status):
    job = finished()
    assert (job["status"], job["completed_at"]) == ("WAITING_APPROVAL", None)
    for _ in range(2):
        resp = decide(client, admin, job, verb)
        assert (resp.status_code, resp.json()["status"]) == (200, status)
    opposite = "reject" if verb == "approve" else "approve"
    resp = decide(client, admin, job, opposite)
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "INVALID_TRANSITION")


def test_decision_on_another_version_is_conflict(client, admin, finished):
    resp = decide(client, admin, finished(), "approve", sha="0" * 64)
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "CONFLICT")


def test_job_without_gate_completes_directly(client, admin, finished):
    job = finished(requires_approval=False)
    assert job["status"] == "COMPLETED"
    assert decide(client, admin, job, "approve").status_code == 409


def test_waiting_job_can_be_cancelled(client, admin, finished):
    resp = client.post(f"/api/v1/jobs/{finished()['id']}/cancel", headers=admin)
    assert resp.json()["status"] == "CANCELLED"


def test_worker_cannot_approve(client, worker, finished):
    assert decide(client, worker.headers, finished(), "approve").status_code == 403


def test_artifacts_are_listed_and_unknown_job_is_404(client, admin, finished):
    items = client.get(f"/api/v1/jobs/{finished()['id']}/artifacts", headers=admin).json()["items"]
    assert [i["name"] for i in items] == ["out.md"]
    resp = client.get(f"/api/v1/jobs/{uuid.uuid4()}/artifacts", headers=admin)
    assert resp.status_code == 404
