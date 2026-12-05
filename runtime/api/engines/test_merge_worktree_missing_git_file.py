"""A lane whose folder lost its ``.git`` file is left whole, with the reason.

Without that file, git in the folder answers for the main checkout. Real git
in throwaway repositories; ``.worktrees/`` is excluded, as an install does.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from runtime.api.engines._merge_prune_test_helpers import (
    _Conn,
    _git,
    _install,
    _repo,
)
from runtime.api.engines.test_cancelled_lane_discard import (
    _CancelledConn,
    _record_calls,
)
from yoke_core.domain import project_identity
from yoke_core.engines import deploy_run_worktree_retirement as _retirement
from yoke_core.engines.deploy_run_worktree_naming import driver_worktree_path
from yoke_core.engines.merge_landed_lane_cleanup import prune_landed_lane
from yoke_core.engines.merge_worktree_cleanliness import assess_lane_residue
from yoke_core.engines.merge_worktree_safe_prune import prune_managed_worktrees

REASON = (
    "its .git file is missing, so Git can't check it; save any files you need, "
    "then run `git worktree repair` in the main checkout so cleanup can check "
    "it again"
)


def _lane(monkeypatch, tmp_path: Path, kind: str):
    """One lane of ``kind``, its sweep inputs, and what the sweep asked for."""
    repo, worktree, branch = _repo(tmp_path)
    (repo / ".git" / "info" / "exclude").write_text(".worktrees/\n")
    _git(worktree, "push", "origin", branch)
    conn = _Conn(branch, terminal=kind == "finished")
    if kind == "cancelled":
        conn = _CancelledConn(branch)
    git_io, _lines = _install(monkeypatch, repo, conn)
    records: list[dict] = []
    if kind == "cancelled":
        monkeypatch.setattr(project_identity, "render_item_ref", lambda _c, _i: "EX-1")
        records = _record_calls(monkeypatch)
    if kind == "deploy-run":
        worktree = driver_worktree_path(repo, "run-20260101-001")
        _git(repo, "worktree", "add", "--detach", str(worktree), "HEAD")
        monkeypatch.setattr(
            _retirement, "_run_record", lambda _run_id: ({"status": "succeeded"}, "")
        )
    fetches: list[list[str]] = []
    real = git_io["run_git"]

    def run_git(argv, cwd=None, capture=False):
        if "fetch" in argv:
            fetches.append(argv)
        return real(argv, cwd=cwd, capture=capture)

    return repo, worktree, {**git_io, "run_git": run_git}, fetches, records


def _sweep(repo: Path, git_io):
    return prune_managed_worktrees(**git_io, repo_root=str(repo), target="main")


def _state(repo: Path, worktree: Path) -> dict[str, object]:
    return {
        "files": {
            path.relative_to(worktree).as_posix(): path.read_bytes()
            for path in sorted(worktree.rglob("*"))
            if path.is_file()
        },
        "records": _git(repo, "worktree", "list", "--porcelain").stdout,
        "branches": _git(repo, "for-each-ref", "refs/heads").stdout,
        "remote": _git(repo, "ls-remote", "--heads", "origin").stdout,
    }


def _reasons(sweep, worktree: Path) -> list[str]:
    return [k.reason for k in sweep.preserved if k.path == str(worktree.resolve())]


@pytest.mark.parametrize("main_dirty", [False, True])
@pytest.mark.parametrize("kind", ["finished", "cancelled", "deploy-run"])
def test_sweeps_leave_it_whole_and_say_why(
    monkeypatch, tmp_path: Path, kind: str, main_dirty: bool
):
    repo, worktree, git_io, fetches, records = _lane(monkeypatch, tmp_path, kind)
    (worktree / ".git").unlink()
    if main_dirty:
        (repo / "README.md").write_text("changed\n", encoding="utf-8")
    before = _state(repo, worktree)

    for _ in range(2):
        sweep = _sweep(repo, git_io)

        assert _state(repo, worktree) == before
        assert sweep.removed == () and sweep.skipped == ""
        assert fetches == [] and records == []
        assert _reasons(sweep, worktree) == [REASON]


def test_direct_landing_cleanup_leaves_it_whole(monkeypatch, tmp_path: Path):
    repo, worktree, git_io, _fetches, _records = _lane(
        monkeypatch, tmp_path, "finished"
    )
    (worktree / ".git").unlink()
    before = _state(repo, worktree)

    [reason] = prune_landed_lane(
        repo_root=str(repo), branch="codex/terminal", target="main", **git_io
    )

    assert _state(repo, worktree) == before
    assert reason.endswith(f"preserved: {REASON}")


@pytest.mark.parametrize("kind, reason", [
    ("finished", "worktree is locked (held)"),
    ("open", "no single terminal owner: its item is still open, or it is shared"),
])
def test_locked_and_open_lanes_keep_their_own_reason(
    monkeypatch, tmp_path: Path, kind: str, reason: str
):
    repo, worktree, git_io, fetches, _records = _lane(monkeypatch, tmp_path, kind)
    if kind == "finished":
        _git(repo, "worktree", "lock", "--reason", "held", str(worktree))
    (worktree / ".git").unlink()
    before = _state(repo, worktree)

    assert _reasons(_sweep(repo, git_io), worktree) == [reason]
    assert _state(repo, worktree) == before and fetches == []


def test_repair_keeps_the_index_and_lets_cleanup_check_the_lane(
    monkeypatch, tmp_path: Path
):
    repo, worktree, git_io, _fetches, _records = _lane(
        monkeypatch, tmp_path, "finished"
    )
    (worktree / "staged.txt").write_text("staged\n", encoding="utf-8")
    _git(worktree, "add", "staged.txt")
    (worktree / ".git").unlink()
    assert _reasons(_sweep(repo, git_io), worktree) == [REASON]

    _git(repo, "worktree", "repair")

    assert _git(worktree, "status", "--porcelain").stdout == "A  staged.txt\n"
    assert _reasons(_sweep(repo, git_io), worktree) == [
        "unignored changes present: staged.txt"
    ]


@pytest.mark.parametrize("then", ["repaired", "folder deleted"])
def test_a_cancelled_lane_is_cleaned_up_afterwards(
    monkeypatch, tmp_path: Path, then: str
):
    repo, worktree, git_io, _fetches, records = _lane(
        monkeypatch, tmp_path, "cancelled"
    )
    (worktree / ".git").unlink()
    assert _reasons(_sweep(repo, git_io), worktree) == [REASON]
    if then == "repaired":
        _git(repo, "worktree", "repair")
    else:
        shutil.rmtree(worktree)

    _sweep(repo, git_io)

    state = _state(repo, worktree)
    assert not worktree.exists()
    assert "codex/terminal" not in f"{state['records']}{state['branches']}"
    assert "codex/terminal" not in state["remote"]
    assert len(records) == 1


def test_a_folder_that_disappears_is_not_reported_as_missing_its_git_file(
    tmp_path: Path,
):
    """Status can succeed just before another process removes the folder."""
    repo, worktree, _branch = _repo(tmp_path)

    def run_git(argv, cwd=None, capture=False):
        result = _git(Path(cwd), *argv, check=False)
        shutil.rmtree(worktree)
        return result

    assert assess_lane_residue(run_git, worktree).reason != REASON
    assert repo.is_dir()
