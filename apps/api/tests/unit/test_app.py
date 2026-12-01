"""App wiring: health, docs, request id, error envelope, body limit, misconfiguration."""

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from ponki_api.main import create_app
from ponki_api.settings import Settings
from ponki_contracts.common import MAX_REQUEST_BODY_BYTES

ADMIN_USER_ID = "11111111-1111-4111-8111-111111111111"
PEPPER = "x" * 40


def test_health_public_and_minimal(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_docs_disabled_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_docs_can_be_enabled_for_local_development(settings):
    app = create_app(settings=settings.model_copy(update={"enable_docs": True}))
    c = TestClient(app)
    assert c.get("/docs").status_code == 200
    assert c.get("/openapi.json").json()["info"]["title"] == "PonkiOS API"


def test_request_id_is_echoed_or_generated(client):
    resp = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert resp.headers["X-Request-ID"] == "abc-123"
    generated = client.get("/health").headers["X-Request-ID"]
    assert len(generated) == 32
    bad = client.get("/health", headers={"X-Request-ID": "<script>"}).headers["X-Request-ID"]
    assert bad != "<script>"


def test_error_envelope_carries_request_id(client):
    resp = client.get("/api/v1/status", headers={"X-Request-ID": "rid-1"})
    assert resp.status_code == 401
    assert resp.headers["X-Request-ID"] == "rid-1"
    assert resp.json()["error"]["request_id"] == "rid-1"


def test_unknown_route_and_method_use_envelope(client):
    resp = client.get("/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    resp = client.delete("/health")
    assert resp.status_code == 405
    assert resp.json()["error"]["code"] == "NOT_FOUND"


def test_body_over_limit_is_413(client, admin):
    big = "a" * (MAX_REQUEST_BODY_BYTES + 1)
    resp = client.post("/api/v1/jobs", content=big, headers=admin)
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert "X-Request-ID" in resp.headers


def test_chunked_body_over_limit_is_413(client, admin):
    def gen():
        for _ in range(MAX_REQUEST_BODY_BYTES // 1024 + 2):
            yield b"a" * 1024

    resp = client.post("/api/v1/jobs", content=gen(), headers=admin)
    assert resp.status_code == 413


def test_malformed_json_is_validation_error(client, admin):
    resp = client.post(
        "/api/v1/jobs", content=b"{not json", headers=admin | {"Content-Type": "application/json"}
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_unhandled_exception_is_sanitised_500(settings):
    app = create_app(settings=settings)
    boom = APIRouter()

    @boom.get("/boom")
    async def _boom() -> None:
        raise RuntimeError("secret pkw_leak")

    app.include_router(boom)
    resp = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "INTERNAL_ERROR"
    assert "pkw_leak" not in resp.text
    assert resp.headers.get("X-Request-ID")


def test_without_repository_factory_data_routes_are_503(settings, admin):
    c = TestClient(create_app(settings=settings), raise_server_exceptions=False)
    resp = c.get("/api/v1/jobs", headers=admin)
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    status = c.get("/api/v1/status", headers=admin)
    assert status.status_code == 200
    assert status.json()["database"] == "unavailable"


def test_missing_settings_fail_closed(monkeypatch, admin):
    for name in ("PONKI_TOKEN_PEPPER", "PONKI_ADMIN_TOKEN_HASH", "PONKI_ADMIN_USER_ID"):
        monkeypatch.delenv(name, raising=False)
    c = TestClient(create_app(), raise_server_exceptions=False)
    assert c.get("/health").status_code == 200
    resp = c.get("/api/v1/status", headers=admin)
    assert resp.status_code == 500
    assert "PONKI" not in resp.text


def test_settings_loaded_lazily_from_environment(monkeypatch, admin_token, admin):
    from ponki_api.security.tokens import hash_token

    monkeypatch.setenv("PONKI_TOKEN_PEPPER", PEPPER)
    monkeypatch.setenv("PONKI_ADMIN_TOKEN_HASH", hash_token(admin_token, PEPPER.encode()))
    monkeypatch.setenv("PONKI_ADMIN_USER_ID", ADMIN_USER_ID)
    c = TestClient(create_app(), raise_server_exceptions=False)
    assert c.get("/api/v1/status", headers=admin).status_code == 200


def test_settings_from_workers_env_object(admin_token):
    from types import SimpleNamespace

    from ponki_api.security.tokens import hash_token

    env = SimpleNamespace(
        PONKI_TOKEN_PEPPER=PEPPER,
        PONKI_ADMIN_TOKEN_HASH=hash_token(admin_token, PEPPER.encode()),
        PONKI_ADMIN_USER_ID=ADMIN_USER_ID,
    )
    s = Settings.from_workers_env(env)
    assert str(s.admin_user_id) == ADMIN_USER_ID
    assert s.enable_docs is False


@pytest.mark.parametrize(
    ("pepper", "digest"),
    [("short", "a" * 64), ("x" * 40, "not-hex"), ("x" * 40, "A" * 64)],
)
def test_settings_validation(pepper, digest):
    with pytest.raises(ValueError, match="validation error"):
        Settings(token_pepper=pepper, admin_token_hash=digest, admin_user_id=ADMIN_USER_ID)


def test_settings_never_expose_secrets(settings):
    text = repr(settings) + str(settings) + settings.model_dump_json()
    assert PEPPER not in text
    assert settings.admin_token_hash.get_secret_value() not in text
