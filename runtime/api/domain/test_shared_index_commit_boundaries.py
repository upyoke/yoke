"""A staged deletion is invisible to the ordinary dirty-tree probes.

Every process inside one linked worktree shares that worktree's index.
A staged deletion has no working-tree counterpart, so the probes that
look for modified and untracked files both come back empty and the tree
reads as clean. The merge preflight in ``merge_worktree_prepare_preflight``
therefore also reads ``git diff --cached --name-only``.
"""

from __future__ import annotations

import subprocess

import pytest


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "lane"
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "test@example.invalid")
    _git(path, "config", "user.name", "Test")
    (path / "kept.py").write_text("original\n", encoding="utf-8")
    (path / "also_kept.py").write_text("original\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "seed")
    return path


class TestStagedDeletionIsVisible:
    def test_staged_deletion_leaves_no_working_tree_trace(self, repo):
        """The premise: why the two ordinary probes miss it."""
        _git(repo, "rm", "-q", "kept.py")
        assert _git(repo, "diff", "--name-only").stdout.strip() == ""
        assert _git(
            repo, "ls-files", "--others", "--exclude-standard",
        ).stdout.strip() == ""
        # Only the index knows.
        assert _git(
            repo, "diff", "--cached", "--name-only",
        ).stdout.strip() == "kept.py"



def _subjects(repo):
    return _git(repo, "log", "--pretty=%s").stdout.splitlines()


def _staged(repo):
    return _git(repo, "diff", "--cached", "--name-only", "--no-renames").stdout.split()


class TestBookkeepingCommitTakesOnlyItsPaths:
    """A bookkeeping commit names its paths; the shared index keeps the rest."""

    def test_staged_deletion_commits_through_only(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only

        (repo / "kept.py").unlink()
        outcome = commit_only(str(repo), ["kept.py"], "bookkeeping", retry="rerun")
        assert outcome.committed and not outcome.refusal
        assert _subjects(repo)[0] == "bookkeeping"
        assert _git(repo, "ls-files", "kept.py").stdout == ""
        assert _git(repo, "status", "--porcelain").stdout == ""

    def test_rename_reported_by_porcelain_commits_both_sides(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only, dirty_paths

        _git(repo, "mv", "kept.py", "moved name.py")
        paths = dirty_paths(str(repo))
        assert sorted(paths) == ["kept.py", "moved name.py"]
        outcome = commit_only(str(repo), paths, "bookkeeping", retry="rerun")
        assert outcome.committed and not outcome.refusal
        assert _git(repo, "status", "--porcelain").stdout == ""
        assert _git(repo, "ls-files").stdout.split("\n")[:2] == [
            "also_kept.py",
            "moved name.py",
        ]

    def test_windows_separators_match_staged_paths(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only

        (repo / "ouroboros").mkdir()
        (repo / "ouroboros" / "simulation-A.md").write_text("x\n", encoding="utf-8")
        _git(repo, "add", "ouroboros/simulation-A.md")
        outcome = commit_only(
            str(repo), ["ouroboros\\simulation-A.md"], "bookkeeping", retry="rerun"
        )
        assert outcome.committed and not outcome.refusal
        assert _git(repo, "status", "--porcelain").stdout == ""

    def test_quoted_path_is_not_mangled(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only, dirty_paths

        # Plain porcelain output quotes a non-ASCII name; -z keeps it raw.
        name = "ouroboros/simulation-é x.md"
        (repo / "ouroboros").mkdir()
        (repo / name).write_text("x\n", encoding="utf-8")
        assert dirty_paths(str(repo)) == [name]
        outcome = commit_only(str(repo), [name], "bookkeeping", retry="rerun")
        assert outcome.committed and not outcome.refusal
        assert _git(repo, "status", "--porcelain").stdout == ""

    def test_foreign_staged_file_refuses_and_commits_nothing(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only

        (repo / "also_kept.py").write_text("someone else\n", encoding="utf-8")
        _git(repo, "add", "also_kept.py")
        (repo / "ouroboros").mkdir()
        (repo / "ouroboros" / "simulation-A.md").write_text("x\n", encoding="utf-8")
        outcome = commit_only(
            str(repo), ["ouroboros/simulation-A.md"], "bookkeeping", retry="`rerun`"
        )
        assert not outcome.committed
        assert "also_kept.py" in outcome.refusal
        assert "`rerun`" in outcome.refusal
        assert _subjects(repo) == ["seed"]
        assert _staged(repo) == ["also_kept.py"]
        assert (repo / "ouroboros" / "simulation-A.md").exists()

    def test_nothing_to_commit_is_not_a_refusal(self, repo):
        from yoke_core.domain.bookkeeping_commit import commit_only

        outcome = commit_only(str(repo), ["kept.py"], "bookkeeping", retry="rerun")
        assert not outcome.committed and not outcome.refusal
        assert _subjects(repo) == ["seed"]
