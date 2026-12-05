"""Uninstall removes only strategy views this install recorded creating.

The manifest's ``created_strategy_files`` proves creation and its hash proves
content. An edited, pre-existing (even byte-identical), tracked or unrecorded
view stays, and ``uninstall --check`` plans the same outcome as the real run.
"""

from __future__ import annotations

from yoke_contracts.project_contract.install_manifest import install_manifest_path
import json

import pytest

from yoke_cli.project_install import files, runner
from yoke_cli.project_install.uninstall import uninstall
from yoke_core.domain.project_install_test_helpers import strategy_entry

from runtime.api.cli.project_install_git_test_support import (
    bind_bundle,
    git,
    local_only_checkout,
    managed_bundle,
    remote_world,
)

MISSION = ".yoke/strategy/MISSION.md"
ENTRY = strategy_entry("MISSION", "# M\n\nv1\n")


@pytest.fixture(autouse=True)
def _offline_install(monkeypatch, tmp_path):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine-home"))
    monkeypatch.delenv("YOKE_MACHINE_CONFIG_FILE", raising=False)
    monkeypatch.delenv("YOKE_ENV", raising=False)
    bundle = managed_bundle()
    bundle["strategy_files"] = [ENTRY]
    bind_bundle(monkeypatch, bundle)
    from yoke_cli.project_install import harness_machine_persist

    monkeypatch.setattr(harness_machine_persist, "persist_harness_report", lambda *a: None)
    monkeypatch.setattr(runner, "sync_local_snapshot_for_write", lambda **_k: {})


def status(root) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=all").stdout


def round_trip(root) -> tuple[dict, dict]:
    check = uninstall(root, check=True)
    report = uninstall(root)
    assert report["outcome"] == "complete", report
    for key in ("strategy_files_removed", "strategy_files_preserved"):
        if key == "strategy_files_preserved":
            # The check lists views left on disk; the report lists records kept.
            assert check[key] == [p for p in report[key] if (root / p).is_file()]
        else:
            assert check[key] == report[key]
    kept = [w for w in report["warnings"] if w.startswith("project_uninstall_strategy_views_kept")]
    assert check["warnings"] == kept
    return check, report


def test_a_fresh_clone_round_trip_leaves_git_status_clean(tmp_path):
    root = remote_world(tmp_path).checkout
    runner.install(root, project_id=7)
    assert files.load_manifest(root)["created_strategy_files"] == [MISSION]

    _, report = round_trip(root)

    assert report["strategy_files_removed"] == [MISSION]
    assert not (root / MISSION).exists()
    assert status(root) == ""


def test_repeat_install_keeps_the_creation_record(tmp_path):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    runner.install(root, project_id=7)
    assert files.load_manifest(root)["created_strategy_files"] == [MISSION]

    _, report = round_trip(root)

    assert report["strategy_files_removed"] == [MISSION]
    assert status(root) == ""


def test_an_edited_created_view_stays_and_is_named(tmp_path):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    (root / MISSION).write_text("# my plan\n")

    check, report = round_trip(root)

    assert report["strategy_files_removed"] == []
    assert check["strategy_files_preserved"] == [MISSION]
    assert (root / MISSION).read_text() == "# my plan\n"
    assert status(root) == f"?? {MISSION}\n"


def test_an_identical_pre_existing_view_is_never_claimed(tmp_path):
    root = local_only_checkout(tmp_path)
    (root / ".yoke/strategy").mkdir(parents=True)
    (root / MISSION).write_text(ENTRY["content"])
    before = status(root)
    runner.install(root, project_id=7)
    assert files.load_manifest(root)["created_strategy_files"] == []

    _, report = round_trip(root)

    assert report["strategy_files_removed"] == []
    assert (root / MISSION).read_text() == ENTRY["content"]
    assert status(root) == before


def test_an_older_manifest_without_the_record_keeps_every_view(tmp_path):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    path = install_manifest_path(root)
    manifest = json.loads(path.read_text())
    del manifest["created_strategy_files"]
    path.write_text(json.dumps(manifest))

    _, report = round_trip(root)

    assert report["strategy_files_removed"] == []
    assert (root / MISSION).is_file()
