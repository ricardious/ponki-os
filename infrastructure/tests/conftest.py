"""Load infrastructure scripts (not a package) as modules for testing."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"infra_{name}", SCRIPTS / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def bundle_check() -> ModuleType:
    return _load("check_worker_bundle")


@pytest.fixture(scope="session")
def boundaries() -> ModuleType:
    return _load("check_dependency_boundaries")


@pytest.fixture(scope="session")
def junit() -> ModuleType:
    return _load("assert_junit")


@pytest.fixture(scope="session")
def schema_check() -> ModuleType:
    return _load("check_schema_revision")
