"""Done's pre-merge bookkeeping commit takes Yoke's files and nothing else."""

from __future__ import annotations

import subprocess

import pytest

from yoke_core.engines import done_transition_merge_ops


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    )


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    _git(tmp_path, "init", "-q", "-b", "main", str(repo))
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    (repo / "app.py").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-q", "-m", "seed")
    (repo / "ouroboros").mkdir()
    (repo / "ouroboros" / "simulation-A.md").write_text("yoke\n", encoding="utf-8")
    return repo


def _subjects(repo):
    return _git(repo, "log", "--format=%s").stdout.splitlines()


def test_foreign_staged_file_refuses_and_commits_nothing(repo):
    (repo / "app.py").write_text("their edit\n", encoding="utf-8")
    _git(repo, "add", "app.py")

    refusal = done_transition_merge_ops._pre_merge_commit(repo, retry="`yoke merge item X`")

    assert "app.py" in refusal and "`yoke merge item X`" in refusal
    assert _subjects(repo) == ["seed"]
    assert _git(repo, "diff", "--cached", "--name-only").stdout.split() == ["app.py"]
    assert "?? ouroboros/" in _git(repo, "status", "--porcelain").stdout


def test_unstaged_foreign_edit_stays_out_of_the_commit(repo):
    (repo / "app.py").write_text("their unstaged edit\n", encoding="utf-8")

    refusal = done_transition_merge_ops._pre_merge_commit(repo, retry="rerun")

    assert refusal == ""
    assert _subjects(repo)[0] == "chore: auto-commit Yoke bookkeeping before merge"
    shown = _git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert shown == ["ouroboros/simulation-A.md"]
    assert _git(repo, "status", "--porcelain").stdout == " M app.py\n"
