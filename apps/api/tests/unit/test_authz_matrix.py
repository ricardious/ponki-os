"""Authorization matrix derived from ``ponki_contracts.routes.ROUTES``."""

import uuid

import pytest

from ponki_api.main import create_app
from ponki_api.security.tokens import generate_token
from ponki_contracts.auth import Role
from ponki_contracts.routes import ROUTES, Access, Route

PROTECTED = [r for r in ROUTES if r.access is not Access.PUBLIC]
ADMIN_ONLY = [r for r in ROUTES if r.access in (Access.ADMIN, Access.ADMIN_ROOT)]
WORKER_ONLY = [
    r for r in ROUTES if r.access in (Access.WORKER, Access.WORKER_SELF, Access.LEASE_HOLDER)
]


def _url(route: Route, worker_id: uuid.UUID | None = None) -> str:
    return route.path.format(
        worker_id=worker_id or uuid.uuid4(),
        job_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        slug="moodle-lab",
    )


def _call(client, route: Route, headers=None, worker_id=None):
    return client.request(route.method, _url(route, worker_id), headers=headers or {}, json=None)


def test_app_registers_exactly_the_contract_routes(settings):
    schema = create_app(settings=settings).openapi()
    registered = {(m.upper(), p) for p, ops in schema["paths"].items() for m in ops}
    assert registered == {(r.method, r.path) for r in ROUTES}


def test_openapi_documents_bearer_security_and_models(settings):
    schema = create_app(settings=settings).openapi()
    assert schema["components"]["securitySchemes"]["HTTPBearer"]["scheme"] == "bearer"
    for route in ROUTES:
        op = schema["paths"][route.path][route.method.lower()]
        assert str(route.success_status) in op["responses"]
        ref = op["responses"][str(route.success_status)]["content"]["application/json"]["schema"]
        assert ref["$ref"].endswith(route.response.__name__)
        if route.access is not Access.PUBLIC:
            assert "401" in op["responses"]
            assert op.get("security")


@pytest.mark.parametrize("route", PROTECTED, ids=lambda r: r.name)
@pytest.mark.parametrize(
    "header",
    [
        None,
        "Bearer",
        "Bearer garbage",
        "Basic Zm9vOmJhcg==",
        f"Token {generate_token(Role.ADMIN)}",
        f"Bearer {generate_token(Role.ADMIN)}",  # well-formed, wrong hash
        f"Bearer {generate_token(Role.WORKER)}",  # well-formed, unknown
        f"Bearer {generate_token(Role.SESSION)}",  # well-formed, unknown
    ],
)
def test_invalid_credentials_are_401(client, route, header):
    headers = {"Authorization": header} if header else {}
    resp = _call(client, route, headers)
    assert resp.status_code == 401
    body = resp.json()["error"]
    assert body["code"] == "UNAUTHENTICATED"
    assert body["message"] == "authentication required"
    assert resp.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("route", ADMIN_ONLY, ids=lambda r: r.name)
def test_worker_token_on_admin_route_is_403(client, worker, route):
    resp = _call(client, route, worker.headers)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize("route", WORKER_ONLY, ids=lambda r: r.name)
def test_admin_token_on_worker_route_is_403(client, admin, route):
    resp = _call(client, route, admin)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize("route", PROTECTED, ids=lambda r: r.name)
def test_expired_or_revoked_worker_token_is_401(client, store, make_worker, route):
    expired = make_worker()
    revoked = make_worker()
    store.advance(0)
    for tok in store.tokens.values():
        if tok.worker_id == revoked.id:
            tok.revoked = True
        if tok.worker_id == expired.id:
            tok.expires_at = store.now
    for cred in (expired, revoked):
        resp = _call(client, route, cred.headers, worker_id=cred.id)
        assert resp.status_code == 401


def test_disabled_worker_is_401(client, store, worker):
    from dataclasses import replace

    store.workers[worker.id] = replace(store.workers[worker.id], enabled=False)
    resp = client.post("/api/v1/jobs/claim", json={}, headers=worker.headers)
    assert resp.status_code == 401


def test_auth_is_checked_before_body_validation(client):
    resp = client.post("/api/v1/jobs", json={"nonsense": True})
    assert resp.status_code == 401
