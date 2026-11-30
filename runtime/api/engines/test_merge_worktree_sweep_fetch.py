"""The sweep fetches its target once, and only for a lane it could remove.

Real git in throwaway repositories, with ``origin/main`` one commit behind
its remote: an idle sweep must not move it, and a sweep with lanes to retire
must judge them against the moved target.
"""

from __future__ import annotations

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
from yoke_core.api import service_client_structured_api_adapter as adapter
from yoke_core.domain import project_identity
from yoke_core.engines import worktree_maintenance
from yoke_core.engines import _merge_worktree_runtime as _runtime
from yoke_core.engines.merge_worktree_safe_prune import prune_managed_worktrees
from yoke_core.tools import session_relay_lane_sweep as relay_sweep


def _advance_remote(tmp_path: Path) -> None:
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    _git(other, "config", "user.email", "test@example.com")
    _git(other, "config", "user.name", "Test")
    _git(other, "commit", "--allow-empty", "-m", "moved")
    _git(other, "push", "origin", "main")


def _refs(repo: Path) -> str:
    return _git(repo, "for-each-ref", "refs/remotes").stdout


def _counted(git_io, *, fail: bool = False):
    """Count the sweep's own target fetches; optionally refuse them."""
    fetches: list[list[str]] = []
    real = git_io["run_git"]

    def run_git(argv, cwd=None, capture=False):
        if argv == ["fetch", "origin", "main"]:
            fetches.append(argv)
            if fail:
                argv = ["fetch", "missing-remote", "main"]
        return real(argv, cwd=cwd, capture=capture)

    return {**git_io, "run_git": run_git}, fetches


@pytest.mark.parametrize("held", ["open", "claimed", "dirty", "locked"])
def test_a_sweep_with_nothing_to_clean_up_does_not_fetch(
    monkeypatch, tmp_path: Path, held: str
):
    repo, worktree, branch = _repo(tmp_path)
    _advance_remote(tmp_path)
    if held == "dirty":
        (worktree / "notes.txt").write_text("keep\n", encoding="utf-8")
    if held == "locked":
        _git(repo, "worktree", "lock", str(worktree))
    conn = _Conn(branch, terminal=held != "open", claimed=held == "claimed")
    git_io, _lines = _install(monkeypatch, repo, conn)
    git_io, fetches = _counted(git_io)
    before = _refs(repo)

    sweep = prune_managed_worktrees(**git_io, repo_root=str(repo), target="main")

    assert sweep.skipped == "" and len(sweep.preserved) == 1
    assert fetches == []
    assert _refs(repo) == before
    assert worktree.is_dir()


@pytest.mark.parametrize("caller", ["lane creation", "relay"])
def test_each_caller_sweeps_idle_without_moving_origin(
    monkeypatch, tmp_path: Path, caller: str
):
    repo, worktree, branch = _repo(tmp_path)
    _advance_remote(tmp_path)
    git_io, _lines = _install(monkeypatch, repo, _Conn(branch, terminal=False))
    monkeypatch.setattr(_runtime, "_run_git", git_io["run_git"])
    before = _refs(repo)

    if caller == "lane creation":
        worktree_maintenance.retire_finished_lanes(str(repo), "main")
    else:
        monkeypatch.setattr(
            "yoke_contracts.machine_config.runtime.load_config", lambda *_a: {}
        )
        monkeypatch.setattr(
            "yoke_contracts.machine_config.schema.mapped_checkouts",
            lambda _config: [(str(repo), 1)],
        )
        monkeypatch.setattr(relay_sweep, "_default_branch", lambda _id: ("main", ""))
        lines: list[str] = []
        relay_sweep.sweep_mapped_checkouts(log=lambda line, **_kw: lines.append(line))
        assert lines[-1] == f"{repo} against main: removed 0, kept 1"

    assert _refs(repo) == before
    assert worktree.is_dir()


def _own_every_lane(conn: _Conn, branches: set[str]) -> None:
    real_execute = conn.execute

    def execute(sql, params=()):
        if params and params[0] in branches:
            conn.branch = params[0]
        return real_execute(sql, params)

    conn.execute = execute


def test_several_lanes_share_one_fetch_of_the_moved_target(
    monkeypatch, tmp_path: Path
):
    """Both lanes landed after this checkout last fetched, so a stale target
    would keep them; the one fetch comes before either is judged."""
    repo, worktree, branch = _repo(tmp_path)
    second = repo / ".worktrees" / "second"
    _git(repo, "worktree", "add", "-b", "second-lane", str(second), "main")
    (worktree / "done.txt").write_text("done\n", encoding="utf-8")
    _git(worktree, "add", "done.txt")
    _git(worktree, "commit", "-m", "landed")
    _git(second, "merge", "--ff-only", branch)
    stale = _git(repo, "rev-parse", "origin/main").stdout.strip()
    _git(worktree, "push", "origin", "HEAD:main")
    # A push moves the tracking ref too; put it back to where it was.
    _git(repo, "update-ref", "refs/remotes/origin/main", stale)
    conn = _Conn(branch)
    _own_every_lane(conn, {branch, "second-lane"})
    git_io, _lines = _install(monkeypatch, repo, conn)
    git_io, fetches = _counted(git_io)
    fetched_before_verdict: list[int] = []
    dispatch = adapter.call_dispatcher

    def watch(*, function_id, **kwargs):
        if function_id == "merge.prune.authority_verdict":
            fetched_before_verdict.append(len(fetches))
        return dispatch(function_id=function_id, **kwargs)

    monkeypatch.setattr(adapter, "call_dispatcher", watch)

    sweep = prune_managed_worktrees(**git_io, repo_root=str(repo), target="main")

    assert fetched_before_verdict[0] == 0
    assert set(sweep.removed) == {str(worktree.resolve()), str(second.resolve())}
    assert len(fetches) == 1


def test_a_stale_target_never_makes_a_lane_look_landed(monkeypatch, tmp_path: Path):
    """The remote dropped a commit this checkout's origin/main still holds."""
    repo, worktree, branch = _repo(tmp_path)
    base = _git(repo, "rev-parse", "main").stdout.strip()
    (worktree / "work.txt").write_text("work\n", encoding="utf-8")
    _git(worktree, "add", "work.txt")
    _git(worktree, "commit", "-m", "backed out")
    _git(worktree, "push", "origin", "HEAD:main")
    _git(tmp_path / "origin.git", "update-ref", "refs/heads/main", base)
    git_io, _lines = _install(monkeypatch, repo, _Conn(branch))

    sweep = prune_managed_worktrees(**git_io, repo_root=str(repo), target="main")

    assert worktree.is_dir()
    assert "is not merged into origin/main" in sweep.preserved[0].reason


@pytest.mark.parametrize("conn_type", [_Conn, _CancelledConn])
@pytest.mark.parametrize("branch_only", [False, True])
def test_a_failed_fetch_removes_no_lane(
    monkeypatch, tmp_path: Path, conn_type, branch_only: bool
):
    repo, worktree, branch = _repo(tmp_path)
    if branch_only:
        _git(repo, "worktree", "remove", str(worktree))
    git_io, lines = _install(monkeypatch, repo, conn_type(branch))
    if conn_type is _CancelledConn:
        monkeypatch.setattr(project_identity, "render_item_ref", lambda _c, _i: "EX-1")
    calls = _record_calls(monkeypatch)
    git_io, fetches = _counted(git_io, fail=True)

    sweep = prune_managed_worktrees(**git_io, repo_root=str(repo), target="main")

    assert sweep.skipped == "could not refresh origin/main"
    assert any("could not refresh origin/main" in line for line in lines)
    assert len(fetches) == 1 and calls == [] and sweep.removed == ()
    assert worktree.is_dir() is not branch_only
    assert branch in _git(repo, "branch", "--list", branch).stdout
