import json
import stat
import sys
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr

from ponki_contracts.jobs import Capability
from ponki_worker.credentials import CredentialStore, WorkerCredentials
from ponki_worker.errors import ConfigurationError
from ponki_worker.settings import WorkerConfig, parse_admin_token, validate_api_url

WORKER_TOKEN = "pkw_" + "Z" * 43

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://api.example.com/", "https://api.example.com"),
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://localhost:8000", "http://localhost:8000"),
        ("http://[::1]:8000", "http://[::1]:8000"),
    ],
)
def test_valid_api_urls(url, expected):
    assert validate_api_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://api.example.com",  # plain HTTP to a remote host
        "https://user:pw@api.example.com",
        "https://api.example.com/?x=1",
        "ftp://api.example.com",
        "not a url",
    ],
)
def test_rejected_api_urls(url):
    with pytest.raises(ConfigurationError):
        validate_api_url(url)


def test_insecure_http_requires_explicit_opt_in():
    assert validate_api_url("http://10.0.0.5:8000", allow_insecure_http=True)


def test_admin_token_shape_is_checked():
    assert parse_admin_token(" pka_" + "a" * 43 + " ").get_secret_value().startswith("pka_")
    with pytest.raises(ConfigurationError):
        parse_admin_token(WORKER_TOKEN)


def test_worker_config_validation():
    with pytest.raises(ConfigurationError):
        WorkerConfig(max_concurrency=0)
    with pytest.raises(ConfigurationError):
        WorkerConfig(poll_min_seconds=10, poll_max_seconds=5)
    with pytest.raises(ConfigurationError):
        WorkerConfig(poll_max_seconds=301, poll_min_seconds=1)


def make_creds(token: str = WORKER_TOKEN, **kw) -> WorkerCredentials:
    data = {
        "worker_id": uuid4(),
        "name": "pc",
        "capabilities": [Capability.ECHO],
        "api_url": "https://api.example.com",
        "token": SecretStr(token),
        "token_expires_at": datetime.now(UTC) + timedelta(days=1),
    }
    data.update(kw)
    return WorkerCredentials(**data)


@posix_only
def test_credentials_roundtrip_with_strict_permissions(tmp_path):
    store = CredentialStore(tmp_path / "ponki")
    creds = make_creds()
    store.save(creds)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.directory.stat().st_mode) == 0o700
    loaded = store.load()
    assert loaded == creds
    assert loaded.token.get_secret_value() == WORKER_TOKEN
    assert WORKER_TOKEN not in repr(loaded)
    assert WORKER_TOKEN not in str(loaded)
    assert not store.path.with_suffix(".tmp").exists()


@posix_only
def test_world_readable_credentials_are_refused(tmp_path):
    store = CredentialStore(tmp_path)
    store.save(make_creds())
    store.path.chmod(0o644)
    with pytest.raises(ConfigurationError, match="chmod 600"):
        store.load()


def test_malformed_token_in_file_is_refused(tmp_path):
    store = CredentialStore(tmp_path)
    store.save(make_creds(token="pka_" + "a" * 43))  # admin token must never be stored
    with pytest.raises(ConfigurationError, match="malformed"):
        store.load()


def test_corrupt_file_is_refused(tmp_path):
    store = CredentialStore(tmp_path)
    store.save(make_creds())
    store.path.write_text(json.dumps({"worker_id": "nope"}))
    store.path.chmod(0o600)
    with pytest.raises(ConfigurationError, match="register again"):
        store.load()


def test_missing_file_returns_none(tmp_path):
    assert CredentialStore(tmp_path).load() is None


def test_expiry():
    assert make_creds(token_expires_at=datetime.now(UTC) - timedelta(seconds=1)).is_expired()
    assert not make_creds().is_expired()
