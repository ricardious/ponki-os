from pathlib import Path


def _contracts_src(tmp_path: Path) -> Path:
    src = tmp_path / "src" / "ponki_contracts"
    src.mkdir(parents=True)
    (src / "__init__.py").write_text("X = 1\n")
    (src / "jobs.py").write_text("Y = 2\n")
    return src


def _good_bundle(tmp_path: Path, src: Path) -> Path:
    modules = tmp_path / "python_modules"
    vendored = modules / "ponki_contracts"
    vendored.mkdir(parents=True)
    for file in src.glob("*.py"):
        (vendored / file.name).write_text(file.read_text())
    (modules / "fastapi").mkdir()
    # Legitimate .pth shipped by workers-runtime-sdk must not be flagged.
    (modules / "_workers_sdk_patch_loader.pth").write_text("import _workers_sdk_patch_loader\n")
    return modules


def test_real_files_pass(tmp_path, bundle_check):
    src = _contracts_src(tmp_path)
    report = bundle_check.check_bundle(_good_bundle(tmp_path, src), src)
    assert report.ok, report.errors


def test_editable_pth_is_rejected(tmp_path, bundle_check):
    src = _contracts_src(tmp_path)
    modules = tmp_path / "python_modules"
    modules.mkdir()
    (modules / "ponki_contracts.pth").write_text(f"{src.parent}\n")
    report = bundle_check.check_bundle(modules, src)
    assert any("not vendored" in e for e in report.errors)
    assert any("editable install leaked" in e for e in report.errors)


def test_stale_contract_file_is_rejected(tmp_path, bundle_check):
    src = _contracts_src(tmp_path)
    modules = _good_bundle(tmp_path, src)
    (src / "jobs.py").write_text("Y = 3\n")
    report = bundle_check.check_bundle(modules, src)
    assert report.errors == ["ponki_contracts/jobs.py differs from the workspace source"]


def test_missing_contract_file_is_rejected(tmp_path, bundle_check):
    src = _contracts_src(tmp_path)
    modules = _good_bundle(tmp_path, src)
    (modules / "ponki_contracts" / "jobs.py").unlink()
    report = bundle_check.check_bundle(modules, src)
    assert any("lacks: jobs.py" in e for e in report.errors)


def test_dev_only_packages_are_rejected(tmp_path, bundle_check):
    src = _contracts_src(tmp_path)
    modules = _good_bundle(tmp_path, src)
    (modules / "alembic").mkdir()
    (modules / "uvicorn-0.38.0.dist-info").mkdir()
    report = bundle_check.check_bundle(modules, src)
    assert len(report.errors) == 2
    assert all("forbidden" in e for e in report.errors)


def test_missing_bundle(tmp_path, bundle_check):
    report = bundle_check.check_bundle(tmp_path / "nope", tmp_path)
    assert not report.ok
