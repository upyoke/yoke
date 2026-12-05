"""Merge-time bookkeeping commits take Yoke's files and nothing else.

Both the repo-root commit and the lane commit share the checkout's index
with whoever else works there. A change Yoke did not write is never
committed: the commit refuses and leaves it staged.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from yoke_core.engines import merge_worktree
from yoke_core.engines import merge_worktree_prepare_state as prepare_state
from yoke_core.engines.merge_worktree import MergeArgs, MergeContext

MANAGED = "ouroboros/simulation-A.md"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )


@pytest.fixture
def repo(tmp_path) -> Path:
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-q", "-m", "seed")
    (repo / "ouroboros").mkdir()
    (repo / MANAGED).write_text("yoke\n", encoding="utf-8")
    return repo


def _stage_foreign(repo: Path) -> None:
    (repo / "app.py").write_text("their edit\n", encoding="utf-8")
    _git(repo, "add", "app.py")


def _subjects(repo):
    return _git(repo, "log", "--format=%s").stdout.splitlines()


def _messages(monkeypatch) -> list[str]:
    messages: list[str] = []
    monkeypatch.setattr(
        merge_worktree, "_print", lambda msg="", err=False: messages.append(msg)
    )
    return messages


class TestRootBookkeepingCommit:
    def test_foreign_staged_after_classification_refuses(self, repo, monkeypatch):
        """A change staged between classification and commit stays theirs."""
        messages = _messages(monkeypatch)
        _stage_foreign(repo)
        monkeypatch.setattr(
            prepare_state, "classify_dirty_files", lambda **_: ([MANAGED], [])
        )
        ctx = MergeContext(args=MergeArgs(branch="YOK-1", resume_command="rerun-me"))
        ctx.repo_root = str(repo)

        result = prepare_state.check_and_clean_root_dirty_state(ctx)

        assert result is not None and result[0] == 4
        assert any("app.py" in m and "`rerun-me`" in m for m in messages)
        assert _subjects(repo) == ["seed"]
        assert _git(repo, "diff", "--cached", "--name-only").stdout.split() == ["app.py"]

    def test_commit_names_only_managed_paths(self, repo, monkeypatch):
        _messages(monkeypatch)
        (repo / "app.py").write_text("their unstaged edit\n", encoding="utf-8")
        monkeypatch.setattr(
            prepare_state, "classify_dirty_files", lambda **_: ([MANAGED], [])
        )
        ctx = MergeContext(args=MergeArgs(branch="YOK-1"))
        ctx.repo_root = str(repo)

        assert prepare_state.check_and_clean_root_dirty_state(ctx) is None

        shown = _git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
        assert shown == [MANAGED]
        assert _git(repo, "status", "--porcelain").stdout == " M app.py\n"


class TestLaneBookkeepingCommit:
    def _lane(self, repo, **kwargs):
        from yoke_core.engines.merge_worktree_bookkeeping import lane_bookkeeping

        return lane_bookkeeping(str(repo), branch="YOK-1", retry="`rerun`", **kwargs)

    def test_user_dirt_blocks_without_committing_bookkeeping(self, repo):
        _stage_foreign(repo)

        outcome = self._lane(repo)

        assert outcome.user_dirty == ["app.py"]
        assert _subjects(repo) == ["seed"]
        assert _git(repo, "diff", "--cached", "--name-only").stdout.split() == ["app.py"]

    def test_clean_lane_commits_only_managed_paths(self, repo):
        outcome = self._lane(repo)

        assert outcome.user_dirty == [] and outcome.refusal == ""
        shown = _git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
        assert shown == [MANAGED]
        assert "YOK-1" in _subjects(repo)[0]

    def test_direct_lane_never_auto_commits(self, repo):
        outcome = self._lane(repo, direct=True)

        assert outcome.user_dirty == [MANAGED]
        assert _subjects(repo) == ["seed"]

    def test_failed_commit_refuses_with_gits_error(self, repo):
        hook = repo / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'hook says no' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)

        outcome = self._lane(repo)

        assert "hook says no" in outcome.refusal and "`rerun`" in outcome.refusal
        assert _subjects(repo) == ["seed"]
