"""A person's own Claude rules stay ordinary Git files after install.

Yoke installs one file into ``.claude/rules``, a folder people also keep
their own rules in. Git refuses to overwrite or discard an untracked file only
while no exclude line covers it, so these scenarios run the real install, the
real fast-forward and the real lane cleanup against throwaway repositories.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from yoke_contracts.project_contract.install_manifest import install_manifest_path

import pytest

from yoke_cli.config import repo_upstream_freshness as freshness
from yoke_cli.project_install import files, runner
from yoke_cli.project_install.uninstall import uninstall
from yoke_core.domain.project_install_test_helpers import DEFAULT_FILES, make_bundle
from yoke_core.engines.merge_landed_lane_cleanup import prune_landed_lane

from runtime.api.cli.project_install_git_test_support import (
    bind_bundle,
    git,
    local_only_checkout,
    remote_world,
)
from runtime.api.engines._merge_landed_lane_test_helpers import (
    BRANCH,
    _land_on_main,
    _run_git,
    build_landed_lane,
)

YOKE_RULE = ".claude/rules/session.md"
OWN_RULE = ".claude/rules/mine.md"
FILE_LINE = "/" + YOKE_RULE
FOLDER_LINE = "/.claude/rules"
MINE = "my own rule\n"


@pytest.fixture(autouse=True)
def _offline_install(monkeypatch, tmp_path):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine-home"))
    monkeypatch.delenv("YOKE_MACHINE_CONFIG_FILE", raising=False)
    monkeypatch.delenv("YOKE_ENV", raising=False)
    rule = {"path": YOKE_RULE, "content": "# Yoke session rules\n"}
    bind_bundle(monkeypatch, make_bundle([*DEFAULT_FILES, rule]))
    from yoke_cli.project_install import harness_machine_persist

    monkeypatch.setattr(harness_machine_persist, "persist_install_glue", lambda *a: None)
    monkeypatch.setattr(runner, "sync_local_snapshot_for_write", lambda **_k: {})


def _write_own_rule(root: Path) -> Path:
    path = root / OWN_RULE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(MINE, encoding="utf-8")
    return path


def _status(root: Path) -> list[str]:
    return git(root, "status", "--porcelain", "--untracked-files=all").stdout.splitlines()


def _ignored(root: Path, rel: str) -> bool:
    done = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", rel], check=False)
    return done.returncode == 0


def _exclude(root: Path) -> Path:
    return root / ".git/info/exclude"


def _exclude_lines(root: Path) -> list[str]:
    return _exclude(root).read_text(encoding="utf-8").splitlines()


def _record_folder_line(root: Path) -> None:
    """Leave the checkout as an install that excluded the whole folder did."""
    exclude = _exclude(root)
    lines = [FOLDER_LINE if line == FILE_LINE else line for line in _exclude_lines(root)]
    exclude.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path = install_manifest_path(root)
    manifest = json.loads(path.read_text(encoding="utf-8"))
    owned = manifest["clone_excludes"]
    manifest["clone_excludes"] = [FOLDER_LINE if e == FILE_LINE else e for e in owned]
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert FOLDER_LINE in _exclude_lines(root)
    assert FOLDER_LINE in manifest["clone_excludes"]


@pytest.mark.parametrize("written", ["before install", "after install"])
def test_a_persons_rule_stays_visible_and_can_be_added(tmp_path, written):
    root = local_only_checkout(tmp_path)
    if written == "before install":
        _write_own_rule(root)
    runner.install(root, project_id=7)
    if written == "after install":
        _write_own_rule(root)

    assert _status(root) == [f"?? {OWN_RULE}"]
    assert (root / YOKE_RULE).is_file() and _ignored(root, YOKE_RULE)

    git(root, "add", OWN_RULE)
    assert _status(root) == [f"A  {OWN_RULE}"]
    git(root, "reset", "-q")
    git(root, "add", "-A")
    assert _status(root) == [f"A  {OWN_RULE}"]


def test_a_branch_switch_refuses_to_overwrite_a_persons_rule(tmp_path):
    root = local_only_checkout(tmp_path)
    git(root, "switch", "-q", "-c", "team")
    (root / OWN_RULE).parent.mkdir(parents=True)
    (root / OWN_RULE).write_text("team rule\n", encoding="utf-8")
    git(root, "add", OWN_RULE)
    git(root, "commit", "-q", "-m", "team rule")
    git(root, "switch", "-q", "main")
    runner.install(root, project_id=7)
    own = _write_own_rule(root)

    switched = subprocess.run(
        ["git", "-C", str(root), "switch", "team"], capture_output=True, check=False
    )

    assert own.read_text(encoding="utf-8") == MINE
    assert switched.returncode != 0
    assert git(root, "branch", "--show-current").stdout.strip() == "main"


def test_the_yoke_fast_forward_refuses_to_overwrite_a_persons_rule(tmp_path):
    world = remote_world(tmp_path)
    root = world.checkout
    runner.install(root, project_id=7)
    own = _write_own_rule(root)
    head = git(root, "rev-parse", "HEAD").stdout
    world.advance_remote(path=OWN_RULE, content="team rule\n", message="team rule")

    result = freshness.refresh_base_branch(str(root), "main")

    assert own.read_text(encoding="utf-8") == MINE
    assert result.state == freshness.STATE_BEHIND_NOT_UPDATED
    assert result.needs_attention
    assert git(root, "rev-parse", "HEAD").stdout == head


def test_lane_cleanup_keeps_a_lane_holding_a_persons_new_rule(tmp_path):
    lane = build_landed_lane(tmp_path)
    runner.install(lane.repo, project_id=7)
    _land_on_main(lane.repo)
    own = _write_own_rule(lane.worktree)

    preserved = prune_landed_lane(
        repo_root=str(lane.repo),
        branch=BRANCH,
        target="main",
        run_git=_run_git,
        emit=lambda *_a, **_kw: None,
    )

    assert own.is_file() and own.read_text(encoding="utf-8") == MINE
    assert len(preserved) == 1
    assert "unignored changes present" in preserved[0]


@pytest.mark.parametrize("rerun", [runner.install, runner.refresh])
def test_a_recorded_folder_line_becomes_the_file_line(tmp_path, rerun):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    _write_own_rule(root)
    if FILE_LINE in _exclude_lines(root):
        _record_folder_line(root)
    assert _status(root) == []

    report = rerun(root, project_id=7)

    lines = _exclude_lines(root)
    owned = files.load_manifest(root)["clone_excludes"]
    assert FOLDER_LINE not in lines and lines.count(FILE_LINE) == 1
    assert FOLDER_LINE not in owned and FILE_LINE in owned
    assert report["clone_excludes"]["removed"] == [FOLDER_LINE]
    assert _status(root) == [f"?? {OWN_RULE}"]
    assert _ignored(root, YOKE_RULE)


@pytest.mark.parametrize("line", ["/my-scratch/", FOLDER_LINE, FILE_LINE])
def test_a_persons_exclude_line_survives_install_refresh_and_uninstall(tmp_path, line):
    root = local_only_checkout(tmp_path)
    exclude = _exclude(root)
    exclude.write_bytes(exclude.read_bytes() + line.encode() + b"\n")
    original = exclude.read_bytes()

    for run in (runner.install, runner.refresh):
        run(root, project_id=7)
        assert _exclude_lines(root).count(line) == 1
        assert line not in files.load_manifest(root)["clone_excludes"]
        assert _ignored(root, YOKE_RULE)
    uninstall(root)

    assert exclude.read_bytes() == original


def test_uninstall_removes_the_yoke_line_and_keeps_a_persons_rule(tmp_path):
    root = local_only_checkout(tmp_path)
    original = _exclude(root).read_bytes()
    runner.install(root, project_id=7)
    own = _write_own_rule(root)
    assert _ignored(root, YOKE_RULE)

    report = uninstall(root)

    assert FILE_LINE in report["clone_excludes_removed"]
    assert _exclude(root).read_bytes() == original
    assert not (root / YOKE_RULE).exists()
    assert own.read_text(encoding="utf-8") == MINE
    assert _status(root) == [f"?? {OWN_RULE}"]
