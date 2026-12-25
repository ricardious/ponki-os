"""Dashboard sign-in: one-use codes, revocable sessions and their limits (ADR-0029)."""

import pytest

from ponki_contracts.auth import Role, token_role

CODES, SESSIONS = "/api/v1/auth/login-codes", "/api/v1/auth/sessions"
REGISTER = {"name": "laptop", "capabilities": ["echo"]}


@pytest.fixture
def sign_in(client, admin):
    def go():
        code = client.post(CODES, headers=admin).json()["code"]
        resp = client.post(SESSIONS, json={"code": code})
        assert resp.status_code == 201, resp.text
        return {"Authorization": f"Bearer {resp.json()['token']}"}

    return go


def test_code_becomes_a_working_session(client, admin, store):
    created = client.post(CODES, headers=admin)
    assert created.status_code == 201
    code = created.json()["code"]
    resp = client.post(SESSIONS, json={"code": f"{code[:5]}-{code[5:]}".lower()})
    token = resp.json()["token"]
    assert token_role(token) is Role.SESSION
    assert client.get("/api/v1/status", headers={"Authorization": f"Bearer {token}"}).is_success
    assert code not in str(store.sessions)
    assert token not in str(store.sessions)


def test_code_works_once(client, admin):
    code = client.post(CODES, headers=admin).json()["code"]
    assert client.post(SESSIONS, json={"code": code}).status_code == 201
    assert client.post(SESSIONS, json={"code": code}).status_code == 401


def test_code_expires_and_a_new_one_voids_the_previous(client, admin, store):
    old = client.post(CODES, headers=admin).json()["code"]
    new = client.post(CODES, headers=admin).json()["code"]
    assert client.post(SESSIONS, json={"code": old}).status_code == 401
    store.advance(5 * 60)
    assert client.post(SESSIONS, json={"code": new}).status_code == 401


def test_session_expires(client, sign_in, store):
    session = sign_in()
    store.advance(30 * 24 * 3600)
    assert client.get("/api/v1/status", headers=session).status_code == 401


def test_logout_closes_only_that_session(client, sign_in):
    one, two = sign_in(), sign_in()
    assert client.post("/api/v1/auth/logout", headers=one).json() == {"revoked": 1}
    assert client.get("/api/v1/status", headers=one).status_code == 401
    assert client.get("/api/v1/status", headers=two).status_code == 200


def test_owner_can_close_every_session(client, admin, sign_in):
    sessions = [sign_in(), sign_in()]
    resp = client.post(f"{SESSIONS}/revoke-all", headers=admin)
    assert resp.json() == {"revoked": 2}
    assert all(client.get("/api/v1/status", headers=s).status_code == 401 for s in sessions)
    assert client.get("/api/v1/status", headers=admin).status_code == 200


@pytest.mark.parametrize(
    ("path", "body"),
    [(CODES, None), (f"{SESSIONS}/revoke-all", None), ("/api/v1/workers/register", REGISTER)],
)
def test_session_cannot_mint_or_revoke_credentials(client, sign_in, path, body):
    resp = client.post(path, headers=sign_in(), json=body)
    assert resp.status_code == 403
    assert resp.json()["error"]["message"] == "administrator token required"


def test_session_of_another_user_is_rejected(client, sign_in, store, other_user_id):
    session = sign_in()
    store.sessions[0]["user_id"] = other_user_id
    assert client.get("/api/v1/status", headers=session).status_code == 401


def test_malformed_code_is_not_echoed(client):
    resp = client.post(SESSIONS, json={"code": "secreto"})
    assert resp.status_code == 422
    assert "secreto" not in resp.text
