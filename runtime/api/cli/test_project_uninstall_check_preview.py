"""``project uninstall --check`` previews exactly what the real run does.

The check runs the uninstall pass with every write skipped, so it changes
nothing on disk (checkout, Git exclude, harness settings, folder trust,
ledger or machine config) and its report equals the real run's on every key
but ``operation``, the field that names the mode.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from yoke_cli.config import machine_uninstall_projects, writer
from yoke_cli.project_install import owned_cleanup
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_cli.project_install.uninstall import uninstall
from yoke_contracts import harness_folder_trust as trust
from yoke_contracts.cursor_permissions import CURSOR_CLI_REL
from yoke_contracts.harness_folder_trust_grant import grant_folder_trust
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_contracts.testing.real_home_isolation import set_home
from yoke_core.domain.project_install_test_helpers import (
    DEFAULT_CONTRACT_FILES,
    contract_entry,
    make_bundle,
    strategy_entry,
)
from runtime.api.cli.project_uninstall_test_support import git, read_json

LABELS_REL = ".yoke/labels"
CLAUDE_LOCAL = ".claude/settings.local.json"
OPERATOR_ALLOW = "Bash(make test)"


def _bundle() -> dict:
    return {
        **make_bundle(
            contract=[
                *DEFAULT_CONTRACT_FILES,
                contract_entry(PROJECT_CONFIG_REL, "file_line_limit=350\n"),
                contract_entry(LABELS_REL, "bug\n"),
            ],
            strategy=[
                strategy_entry("mission", "Our mission.\n"),
                strategy_entry("roadmap", "Our roadmap.\n"),
            ],
        ),
        "claude_settings_permissions": {
            "allow": ["Bash(yoke:*)"],
            "auto_memory_enabled": False,
        },
        "claude_settings_status_line": {"type": "command", "command": "yoke-status"},
    }


def _snapshot(base: Path) -> dict[str, str]:
    """Every path under *base* with its bytes' digest; Git's index is a cache."""
    state = {}
    for path in sorted(base.rglob("*")):
        rel = path.relative_to(base).as_posix()
        if path.name == "index" and path.parent.name == ".git":
            continue
        if path.is_symlink():
            state[rel] = "link:" + os.readlink(path)
        elif path.is_dir():
            state[rel] = "dir"
        else:
            state[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return state


def _preview(report: dict) -> dict:
    return {key: value for key, value in report.items() if key != "operation"}


def _check_then_run(base: Path, root: Path, **kwargs) -> tuple[dict, dict]:
    before = _snapshot(base)
    status = git(root, "status", "--porcelain", "--untracked-files=all", "--ignored")
    check = uninstall(root, check=True, **kwargs)
    assert _snapshot(base) == before
    assert git(root, "status", "--porcelain", "--untracked-files=all", "--ignored") == status
    assert check["operation"] == "uninstall-check"
    report = uninstall(root, **kwargs)
    assert report["operation"] == "uninstall"
    assert _preview(check) == _preview(report)
    return check, report


def _repo(root: Path) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-b", "main")
    git(root, "config", "maintenance.auto", "false")
    git(root, "config", "gc.auto", "0")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.com")
    (root / "app.txt").write_text("operator code\n")
    git(root, "add", "app.txt")
    git(root, "commit", "--no-verify", "-m", "Project")
    return root


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    set_home(monkeypatch, str(home))
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    return home


def test_check_previews_edited_deleted_and_local_files(tmp_path, home):
    root = _repo(tmp_path / "repo")
    apply_bundle(root, _bundle(), source="test")
    config = root / PROJECT_CONFIG_REL
    config.write_text(config.read_text() + "file_line_limit=500\n")
    (root / LABELS_REL).unlink()
    (root / ".yoke/notes.md").write_text("my notes\n")
    roadmap = sorted((root / ".yoke/strategy").iterdir())[-1]
    roadmap.write_text("# my roadmap\n")

    check, report = _check_then_run(tmp_path, root)

    assert check["outcome"] == "complete"
    assert check["contract_files_preserved_modified"] == [PROJECT_CONFIG_REL]
    assert check["contract_files_already_absent"] == [LABELS_REL]
    assert f"{PROJECT_CONFIG_REL} has local modifications; preserved" in " ".join(
        check["warnings"]
    )
    assert check["settings_status_line_removed"] == {"removed": True}
    assert check["settings_permissions_removed"]["deleted_file"] is True
    assert check["clone_excludes_removed"] and check["manifest_removed"]
    kept = [w for w in check["warnings"] if w.startswith("project_uninstall_")]
    assert [w.split(":")[0] for w in kept] == [
        "project_uninstall_strategy_views_kept",
        "project_uninstall_local_files_kept",
    ]
    assert roadmap.relative_to(root).as_posix() in kept[0]
    assert PROJECT_CONFIG_REL in kept[1] and ".yoke/notes.md" in kept[1]
    # The real run did what the check said.
    assert config.is_file() and not (root / CLAUDE_LOCAL).exists()
    assert report["outcome"] == "complete"


@pytest.fixture
def registered(tmp_path, home):
    """An install with seeded Claude and Cursor regions, trust and a mapping."""
    config = tmp_path / "machine/config.json"
    writer.set_connection(
        "local",
        transport="https",
        api_url="https://fixture.invalid",
        token="fixture-only",
        path=config,
    )
    trust.claude_state_path().write_text('{"projects": {}, "signIn": "keep"}')
    (home / ".codex").mkdir()
    (home / ".codex/config.toml").write_text('# personal\nmodel = "keep"\n')
    trust.cursor_projects_root().mkdir(parents=True)
    root = _repo(tmp_path / "repo")
    # An operator Allow entry before install keeps the settings file theirs.
    (root / ".claude").mkdir()
    (root / CLAUDE_LOCAL).write_text(
        json.dumps({"permissions": {"allow": [OPERATOR_ALLOW]}}) + "\n"
    )
    apply_bundle(root, {**_bundle(), "project_id": 7}, source="fixture")
    writer.register_project(root, 7, path=config)
    grant_folder_trust(root)
    return root, config


@pytest.mark.parametrize("owned", [True, False], ids=["owned", "registered by hand"])
def test_check_previews_settings_registration_and_trust(tmp_path, registered, owned):
    root, config = registered
    if owned:
        owned_cleanup.record_registration(root, 7, config)
    # A trust entry edited after Yoke wrote it stays and is reported.
    state = read_json(trust.claude_state_path())
    state["projects"][trust.claude_trust_key(root)][trust.CLAUDE_TRUST_KEY] = "edited"
    trust.claude_state_path().write_text(json.dumps(state))

    check, report = _check_then_run(tmp_path, root, config_path=config)

    assert check["outcome"] == ("complete" if owned else "partial")
    registration = check["local_cleanup"]["registration"]
    assert registration["status"] == ("removed" if owned else "preserved")
    rows = {row["harness"]: row["status"] for row in check["local_cleanup"]["trust"]}
    assert rows["claude-code"] == "preserved"
    # Unproven registration ownership keeps only the mapping; trust still goes.
    assert rows["codex"] == rows["cursor"] == "removed"
    assert check["settings_permissions_removed"]["removed_allow"] == ["Bash(yoke:*)"]
    assert check["settings_permissions_removed"]["deleted_file"] is False
    assert CURSOR_CLI_REL in check["cursor_permissions_removed"]["deleted_files"]
    codes = [w.split(":")[0] for w in check["warnings"]]
    assert "project_uninstall_trust_modified" in codes
    assert ("project_uninstall_registration_ownership_unknown" in codes) is not owned
    assert check["manifest_removed"] is owned
    # The real run left exactly what the check named.
    allow = read_json(root / CLAUDE_LOCAL)["permissions"]["allow"]
    assert allow == [OPERATOR_ALLOW]
    assert report["outcome"] == check["outcome"]


def test_check_previews_lane_removal_and_lane_trust(tmp_path, registered):
    root, config = registered
    owned_cleanup.record_registration(root, 7, config)
    lane = root / ".worktrees" / "lane-one"
    git(root, "worktree", "add", "-b", "lane-one", str(lane))
    grant_folder_trust(lane)

    check, report = _check_then_run(
        tmp_path, root, config_path=config, remove_lanes=True
    )

    assert check["lanes_removed"] == [str(lane.resolve())]
    assert check["lane_branches_kept"] == ["lane-one"]
    assert check["outcome"] == "complete"
    # The removed lane's trust leaves through the lane-path cleanup.
    reasons = {row["reason"] for row in check["local_cleanup"]["trust"]}
    assert "retired_lane_path_state" in reasons
    assert not lane.exists() and report["lanes_removed"] == check["lanes_removed"]


def test_check_without_manifest_previews_the_registration_removal(tmp_path, home):
    config = tmp_path / "machine/config.json"
    writer.set_connection(
        "local",
        transport="https",
        api_url="https://fixture.invalid",
        token="fixture-only",
        path=config,
    )
    root = _repo(tmp_path / "repo")
    writer.register_project(root, 7, path=config)

    check, _ = _check_then_run(tmp_path, root, config_path=config)

    assert check["local_cleanup"]["registration"]["status"] == "removed"


def test_machine_preflight_leaves_the_warnings_to_the_real_project_step(tmp_path):
    stdout = json.dumps({"warnings": ["project_uninstall_local_files_kept: x"]})
    check = machine_uninstall_projects.project_args(tmp_path, tmp_path, check=True)
    real = machine_uninstall_projects.project_args(tmp_path, tmp_path)
    assert machine_uninstall_projects.warnings(check, stdout) == []
    assert machine_uninstall_projects.warnings(real, stdout) == [
        "project_uninstall_local_files_kept: x"
    ]
