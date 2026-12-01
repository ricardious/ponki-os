def test_repository_lock_respects_boundaries(boundaries):
    graph = boundaries.load_runtime_graph(boundaries.REPO_ROOT / "uv.lock")
    assert boundaries.check(graph) == []


def test_worker_depending_on_asyncpg_is_rejected(boundaries):
    graph = {
        "ponki-contracts": {"pydantic"},
        "pydantic": set(),
        "ponki-api": {"ponki-contracts", "asyncpg"},
        "asyncpg": set(),
        "ponki-worker": {"ponki-contracts", "helper"},
        "helper": {"asyncpg"},  # transitive leak
    }
    errors = boundaries.check(graph)
    assert errors == ["ponki-worker runtime pulls forbidden packages: asyncpg"]


def test_api_runtime_must_not_pull_migration_tooling(boundaries):
    graph = {
        "ponki-contracts": {"pydantic"},
        "pydantic": set(),
        "ponki-api": {"ponki-contracts", "alembic"},
        "alembic": {"sqlalchemy"},
        "sqlalchemy": {"greenlet"},
        "greenlet": set(),
        "ponki-worker": {"ponki-contracts"},
    }
    (error,) = boundaries.check(graph)
    assert "alembic, greenlet, sqlalchemy" in error


def test_contracts_must_stay_pure_pydantic(boundaries):
    graph = {
        "ponki-contracts": {"pydantic", "orjson"},
        "pydantic": set(),
        "orjson": set(),
        "ponki-api": {"ponki-contracts"},
        "ponki-worker": {"ponki-contracts"},
    }
    (error,) = boundaries.check(graph)
    assert "orjson" in error
