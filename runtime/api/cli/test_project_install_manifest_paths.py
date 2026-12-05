"""The install record names only safe contract and strategy paths."""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_cli.project_install import files as project_install_files
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_core.domain.project_install_test_helpers import make_bundle


def _manifest(*, strategy_files: dict[str, str] | None = None) -> dict:
    return {
        "manifest_schema": 1,
        "contract_files": {},
        "strategy_files": strategy_files or {},
    }


def _repo(tmp_path):
    repo = tmp_path / "external-project"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    return repo


def test_install_refuses_a_recorded_noncanonical_strategy_path(tmp_path) -> None:
    repo = _repo(tmp_path)
    manifest_path = project_install_files.write_manifest(repo, _manifest())
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    unsafe = ".retired/planning/MISSION.md"
    manifest["strategy_files"][unsafe] = "2" * 64
    recorded = json.dumps(manifest) + "\n"
    manifest_path.write_text(recorded, encoding="utf-8")
    project_file = repo / unsafe
    project_file.parent.mkdir(parents=True)
    project_file.write_text("project-owned\n", encoding="utf-8")

    with pytest.raises(ProjectInstallError) as refused:
        apply_bundle(repo, make_bundle())

    message = str(refused.value)
    assert f"unsafe strategy path {unsafe!r}" in message
    assert f"Recovery: remove the {unsafe!r} entry from strategy_files" in message
    assert project_file.read_text(encoding="utf-8") == "project-owned\n"
    assert manifest_path.read_text(encoding="utf-8") == recorded


def test_new_manifest_write_keeps_strategy_paths_strict(tmp_path) -> None:
    repo = _repo(tmp_path)
    unsafe = _manifest(
        strategy_files={".legacy/planning/MISSION.md": "3" * 64}
    )

    with pytest.raises(
        ProjectInstallError,
        match="unsafe strategy path",
    ):
        project_install_files.write_manifest(repo, unsafe)
