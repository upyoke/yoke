"""Project install runs only from the main checkout, never a linked worktree.

The install record lives in the clone's common Git directory and every
worktree shares it, so an install from a lane would overwrite the record with
that lane's view of the files.
"""

from __future__ import annotations

import shlex

import pytest

from yoke_cli import main as yoke_cli_main
from yoke_cli.project_install import runner
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.project_contract.install_manifest import install_manifest_path

from runtime.api.cli.project_install_git_test_support import (
    bind_bundle,
    git,
    local_only_checkout,
)


@pytest.fixture(autouse=True)
def _offline_install(monkeypatch, tmp_path):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine-home"))
    monkeypatch.delenv("YOKE_MACHINE_CONFIG_FILE", raising=False)
    monkeypatch.delenv("YOKE_ENV", raising=False)
    bind_bundle(monkeypatch)
    from yoke_cli.project_install import harness_machine_persist

    monkeypatch.setattr(harness_machine_persist, "persist_harness_report", lambda *a: None)
    monkeypatch.setattr(runner, "sync_local_snapshot_for_write", lambda **_k: {})


def _with_lane(tmp_path):
    root = local_only_checkout(tmp_path)
    lane = root / ".worktrees" / "lane"
    git(root, "worktree", "add", "-q", "-b", "lane", str(lane))
    return root.resolve(), lane.resolve()


def test_install_from_a_linked_worktree_refuses_and_names_the_main_checkout(tmp_path):
    root, lane = _with_lane(tmp_path)
    runner.install(root, project_id=7)
    record = install_manifest_path(root).read_bytes()

    with pytest.raises(ProjectInstallError) as refused:
        runner.install(lane, project_id=7)

    message = str(refused.value)
    assert message.startswith("project_install_linked_worktree:")
    assert f"Recovery: run `yoke project install {shlex.quote(str(root))}`" in message
    assert install_manifest_path(root).read_bytes() == record


def test_the_command_refuses_a_lane_before_any_write(tmp_path, capsys):
    root, lane = _with_lane(tmp_path)

    code = yoke_cli_main.main(["project", "install", str(lane), "--project-id", "7"])

    assert code == 1
    assert "project_install_linked_worktree" in capsys.readouterr().err
    assert not install_manifest_path(root).exists()
