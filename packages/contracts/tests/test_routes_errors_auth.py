import pytest
from pydantic import ValidationError

from ponki_contracts.auth import Role, token_role
from ponki_contracts.errors import ERROR_HTTP_STATUS, ErrorCode, error_response
from ponki_contracts.routes import ROUTES, Access
from ponki_contracts.workers import WorkerRegisterRequest


def test_route_table_matches_spec():
    expected = {
        ("GET", "/health"): Access.PUBLIC,
        ("GET", "/api/v1/status"): Access.ADMIN,
        ("POST", "/api/v1/auth/login-codes"): Access.ADMIN_ROOT,
        ("POST", "/api/v1/auth/sessions"): Access.PUBLIC,
        ("POST", "/api/v1/auth/logout"): Access.ADMIN,
        ("POST", "/api/v1/auth/sessions/revoke-all"): Access.ADMIN_ROOT,
        ("POST", "/api/v1/workers/register"): Access.ADMIN_ROOT,
        ("GET", "/api/v1/workers"): Access.ADMIN,
        ("POST", "/api/v1/workers/{worker_id}/heartbeat"): Access.WORKER_SELF,
        ("POST", "/api/v1/jobs"): Access.ADMIN,
        ("GET", "/api/v1/jobs"): Access.ADMIN,
        ("GET", "/api/v1/jobs/{job_id}"): Access.ADMIN,
        ("POST", "/api/v1/jobs/claim"): Access.WORKER,
        ("POST", "/api/v1/jobs/{job_id}/heartbeat"): Access.LEASE_HOLDER,
        ("POST", "/api/v1/jobs/{job_id}/complete"): Access.LEASE_HOLDER,
        ("POST", "/api/v1/jobs/{job_id}/fail"): Access.LEASE_HOLDER,
        ("POST", "/api/v1/jobs/{job_id}/cancel"): Access.ADMIN,
        ("GET", "/api/v1/jobs/{job_id}/artifacts"): Access.ADMIN,
        ("POST", "/api/v1/jobs/{job_id}/approve"): Access.ADMIN,
        ("POST", "/api/v1/jobs/{job_id}/reject"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/targets"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/targets"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/targets/{slug}/status"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/targets/{slug}/worker-status"): Access.WORKER,
        ("GET", "/api/v1/quizzes/defaults"): Access.ADMIN,
        ("PUT", "/api/v1/quizzes/defaults"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/resolve-url"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/compare"): Access.ADMIN,
        ("POST", "/api/v1/quizzes"): Access.ADMIN,
        ("GET", "/api/v1/quizzes"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/{run_id}"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/{run_id}/cancel"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/{run_id}/results"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/{run_id}/events"): Access.ADMIN,
        ("GET", "/api/v1/quizzes/{run_id}/metrics"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/{run_id}/sync-grades"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/{run_id}/answer-keys"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/{run_id}/grade"): Access.ADMIN,
        ("POST", "/api/v1/quizzes/{run_id}/worker-sync"): Access.WORKER,
    }
    assert {(r.method, r.path): r.access for r in ROUTES} == expected
    assert len({r.name for r in ROUTES}) == len(ROUTES)


def test_only_health_and_code_exchange_are_public():
    assert [r.name for r in ROUTES if r.access is Access.PUBLIC] == ["health", "session_create"]


def test_every_error_code_has_status():
    assert set(ERROR_HTTP_STATUS) == set(ErrorCode)
    status, body = error_response(ErrorCode.LEASE_LOST, "lease expired", request_id="r1")
    assert status == 409
    assert body == {
        "error": {
            "code": "LEASE_LOST",
            "message": "lease expired",
            "request_id": "r1",
            "details": [],
        }
    }


@pytest.mark.parametrize(
    ("token", "role"),
    [
        ("pka_" + "A" * 43, Role.ADMIN),
        ("pkw_" + "b-_" * 14 + "c", Role.WORKER),
        ("pks_" + "A" * 43, Role.SESSION),
        ("pkw_" + "A" * 42, None),
        ("pkx_" + "A" * 43, None),
        ("Bearer pka_" + "A" * 43, None),
        ("", None),
    ],
)
def test_token_role(token, role):
    assert token_role(token) == role


def test_worker_register_rejects_unknown_or_duplicate_capabilities():
    WorkerRegisterRequest(name="laptop", capabilities=["echo"])
    for caps in (["echo", "echo"], ["shell"], []):
        with pytest.raises(ValidationError):
            WorkerRegisterRequest.model_validate({"name": "laptop", "capabilities": caps})
