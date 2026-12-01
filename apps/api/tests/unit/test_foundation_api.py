import uuid

import pytest
from fastapi.testclient import TestClient

from ponki_api.main import create_app
from ponki_api.repositories import interfaces
from ponki_api.security.tokens import (
    generate_token,
    hash_token,
    lease_token_fingerprint,
    verify_token,
)
from ponki_contracts.auth import Role, token_role

PEPPER = b"p" * 32


def test_health_is_minimal_and_docs_disabled():
    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


@pytest.mark.parametrize("role", list(Role))
def test_generated_tokens_are_well_formed_and_unique(role):
    tokens = {generate_token(role) for _ in range(50)}
    assert len(tokens) == 50
    assert all(token_role(t) is role for t in tokens)


def test_hash_and_verify():
    token = generate_token(Role.WORKER)
    digest = hash_token(token, PEPPER)
    assert len(digest) == 64
    assert token not in digest
    assert verify_token(token, digest, PEPPER)
    assert not verify_token(token, digest, b"q" * 32)
    assert not verify_token(generate_token(Role.WORKER), digest, PEPPER)
    assert not verify_token("garbage", digest, PEPPER)
    with pytest.raises(ValueError, match="pepper"):
        hash_token(token, b"short")


def test_lease_fingerprint_is_stable_and_not_the_token():
    lease = uuid.uuid4()
    assert lease_token_fingerprint(lease) == lease_token_fingerprint(lease)
    assert str(lease) not in lease_token_fingerprint(lease)


def test_repository_protocols_are_exported():
    for name in interfaces.__all__:
        assert hasattr(interfaces, name)
