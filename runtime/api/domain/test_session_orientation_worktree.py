"""Orientation reads Git facts from the session's worktree, not its owner.

A lane worktree shares its owning checkout's Yoke install, so project root,
setup and rules come from the owner while branch and commit must describe
the worktree the agent actually runs in.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_core.domain import session_orientation as so


def _git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _commit(cwd: Path, subject: str) -> None:
    _git(cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit",
         "--allow-empty", "-q", "-m", subject)


@pytest.fixture()
def owner(tmp_path: Path, monkeypatch) -> Path:
    """An installed project (untracked ``.yoke``) with one lane worktree."""
    root = (tmp_path / "owner").resolve()
    root.mkdir()
    (root / ".yoke").mkdir()
    (root / "src" / "pkg").mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    _commit(root, "owning checkout commit")
    _git(root, "worktree", "add", "-q", "-b", "lane-branch",
         str(root / ".worktrees" / "lane"))
    _commit(root / ".worktrees" / "lane", "lane worktree commit")
    (root / ".worktrees" / "lane" / "nested" / "dir").mkdir(parents=True)
    monkeypatch.setattr(so, "_advisory_lines", lambda _root: [])
    monkeypatch.setattr(so, "_startup_block_lines", lambda: [])
    monkeypatch.setattr(
        so, "get_setup_facts_summary",
        lambda: SimpleNamespace(orientation_lines=lambda _root: []),
    )
    return root


def _render(cwd: Path) -> str:
    return so.render_scoped_orientation({"session_id": "sess"}, cwd)


def test_owning_checkout_reports_its_own_branch_and_commit(owner: Path) -> None:
    out = _render(owner)
    assert f"Root: {owner}" in out
    assert "Current branch: main" in out
    assert "owning checkout commit" in out


def test_nested_worktree_directory_reports_the_worktree(owner: Path) -> None:
    lane = owner / ".worktrees" / "lane"
    out = _render(lane / "nested" / "dir")
    assert f"Root: {owner}" in out
    assert "Current branch: lane-branch" in out
    assert _git(lane, "log", "--oneline", "-1") in out
    assert "owning checkout commit" not in out


def test_nested_owning_directory_reports_the_owner(owner: Path) -> None:
    out = _render(owner / "src" / "pkg")
    assert f"Root: {owner}" in out
    assert "Current branch: main" in out
    assert "owning checkout commit" in out
    assert "lane worktree commit" not in out


def test_project_without_git_omits_git_context(tmp_path: Path, owner) -> None:
    project = tmp_path / "plain"
    (project / ".yoke").mkdir(parents=True)
    out = _render(project)
    assert f"Root: {project.resolve()}" in out
    assert "Current branch:" not in out
    assert "Recent commit:" not in out
