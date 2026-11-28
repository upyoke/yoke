"""Project install, refresh and uninstall leave Git state alone.

Every scenario snapshots what Git records — HEAD, every ref, the index,
local config (remotes and branches), the linked worktrees and the bytes of
every tracked file — and proves the run changed none of it. Only the clone's
own ``.git/info/exclude`` may change, and only by lines the install owns.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_cli.project_install import files, runner
from yoke_cli.project_install.uninstall import uninstall

from runtime.api.cli.project_install_git_test_support import (
    OPERATOR_TEXT,
    bind_bundle,
    git,
    identify,
    local_only_checkout,
    remote_world,
)

SKILL = ".agents/skills/yoke/SKILL.md"


@pytest.fixture(autouse=True)
def _offline_install(monkeypatch, tmp_path):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine-home"))
    monkeypatch.delenv("YOKE_MACHINE_CONFIG_FILE", raising=False)
    monkeypatch.delenv("YOKE_ENV", raising=False)
    bind_bundle(monkeypatch)
    from yoke_cli.project_install import harness_machine_persist

    monkeypatch.setattr(harness_machine_persist, "persist_install_glue", lambda *a: None)
    monkeypatch.setattr(runner, "sync_local_snapshot_for_write", lambda **_k: {})


def _maybe(root: Path, *args: str) -> str:
    import subprocess

    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else f"unborn:{done.returncode}"


def git_state(root: Path) -> dict[str, object]:
    """Everything install may not change, read without mutating it."""
    tracked = [p for p in git(root, "ls-files", "-z").stdout.split("\0") if p]
    return {
        "head": _maybe(root, "rev-parse", "HEAD"),
        "symbolic_head": _maybe(root, "symbolic-ref", "HEAD"),
        "refs": git(root, "for-each-ref", "--format=%(refname) %(objectname)").stdout,
        "index": git(root, "ls-files", "-s").stdout,
        "config": git(root, "config", "--local", "--list").stdout,
        "worktrees": git(root, "worktree", "list", "--porcelain").stdout,
        "tracked_bytes": {rel: (root / rel).read_bytes() for rel in tracked if (root / rel).is_file()},
    }


def status(root: Path) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=all").stdout


def exclude_file(root: Path) -> Path:
    return root / git(root, "rev-parse", "--git-path", "info/exclude").stdout.strip()


def test_a_clean_checkout_behind_its_remote_is_neither_fetched_nor_moved(tmp_path):
    world = remote_world(tmp_path)
    advanced = world.advance_remote(path="NEWS.md", content="news\n", message="teammate")
    before = git_state(world.checkout)

    report = runner.install(world.checkout, project_id=7)

    assert git_state(world.checkout) == before
    assert world.remote_tip() == advanced
    assert world.remote_subjects()[0] == "teammate"
    assert status(world.checkout) == ""
    assert (world.checkout / SKILL).is_file()
    # The tracked AGENTS.md is the project's: no managed block is written.
    assert (world.checkout / "AGENTS.md").read_text() == OPERATOR_TEXT
    assert "AGENTS.md" in report["tracked_paths_preserved"]
    for gone in ("commit", "publication", "checkout", "git_credentials"):
        assert gone not in report


def test_a_dirty_feature_branch_keeps_its_branch_index_and_edits(tmp_path):
    world = remote_world(tmp_path)
    root = world.checkout
    git(root, "switch", "-q", "-c", "feature")
    (root / "README.md").write_text("work in progress\n")
    (root / "staged.txt").write_text("staged\n")
    git(root, "add", "staged.txt")
    (root / "notes.txt").write_text("scratch\n")
    before, dirty = git_state(root), status(root)
    readme = (root / "README.md").read_bytes()

    runner.install(root, project_id=7)

    assert git_state(root) == before
    assert status(root) == dirty
    assert (root / "README.md").read_bytes() == readme


def test_an_unborn_repository_stays_unborn(tmp_path):
    root = tmp_path / "unborn"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    identify(root)
    before = git_state(root)

    runner.install(root, project_id=7)

    assert git_state(root) == before
    assert str(before["head"]).startswith("unborn:")
    assert status(root) == ""
    assert (root / SKILL).is_file()
    assert (root / "AGENTS.md").is_file()


def test_a_linked_worktree_is_untouched_by_installing_its_main_checkout(tmp_path):
    world = remote_world(tmp_path)
    lane = tmp_path / "lane"
    git(world.checkout, "worktree", "add", "-q", "-b", "lane", str(lane))
    (lane / "lane-work.txt").write_text("lane edit\n")
    main_before, lane_before, lane_dirty = (
        git_state(world.checkout), git_state(lane), status(lane)
    )

    runner.install(world.checkout, project_id=7)

    assert git_state(world.checkout) == main_before
    assert git_state(lane) == lane_before
    assert status(lane) == lane_dirty
    assert not (lane / SKILL).exists()


def test_two_projects_keep_separate_excludes_and_uninstall_one(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = local_only_checkout(tmp_path / "a")
    second = local_only_checkout(tmp_path / "b")
    runner.install(first, project_id=7)
    runner.install(second, project_id=7)
    second_exclude = exclude_file(second).read_bytes()

    uninstall(first)

    assert status(first) == "" and status(second) == ""
    assert not (first / SKILL).exists()
    assert (second / SKILL).is_file()
    assert exclude_file(second).read_bytes() == second_exclude


def test_repeat_install_changes_no_exclude_line_and_stays_clean(tmp_path):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    exclude = exclude_file(root).read_bytes()
    before = git_state(root)

    report = runner.refresh(root, project_id=7)

    assert exclude_file(root).read_bytes() == exclude
    assert report["clone_excludes"]["layer_added"] == []
    assert git_state(root) == before
    assert status(root) == ""


def test_a_tracked_settings_file_is_never_merged_into(tmp_path):
    root = local_only_checkout(tmp_path)
    settings = root / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text('{"model": "team choice"}\n')
    git(root, "add", ".claude/settings.json")
    git(root, "commit", "-q", "-m", "team settings")
    before = git_state(root)

    report = runner.install(root, project_id=7)

    assert git_state(root) == before
    assert settings.read_text() == '{"model": "team choice"}\n'
    assert ".claude/settings.json" in report["tracked_paths_preserved"]
    assert ".claude/settings.json" not in files.load_manifest(root)["hook_entries"]


def test_uninstall_restores_the_pre_install_checkout_and_its_own_excludes(tmp_path):
    world = remote_world(tmp_path)
    root = world.checkout
    exclude = exclude_file(root)
    exclude.write_bytes(exclude.read_bytes() + b"/operator-scratch/\n")
    original_exclude, before, clean = exclude.read_bytes(), git_state(root), status(root)

    runner.install(root, project_id=7)
    report = uninstall(root)

    assert report["outcome"] == "complete", report
    assert "commit" not in report
    assert git_state(root) == before
    assert status(root) == clean
    assert exclude.read_bytes() == original_exclude
    assert not (root / SKILL).exists()


def test_uninstall_keeps_a_user_edited_install_file(tmp_path):
    root = local_only_checkout(tmp_path)
    runner.install(root, project_id=7)
    (root / SKILL).write_text("# my notes\n")
    before = git_state(root)

    report = uninstall(root)

    assert git_state(root) == before
    assert (root / SKILL).read_text() == "# my notes\n"
    assert SKILL in report["files_skipped_modified"]
