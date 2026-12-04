"""Done's closeout never commits or publishes what Yoke did not write.

Every landing route publishes its own merge, so closeout has nothing of its
own to commit or push. These tests run the real closeout against a
throwaway checkout and a bare origin, with someone else's edit staged in the
shared index, and prove the edit stays theirs and origin stays put.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest import mock

import pytest

from yoke_core.engines import done_transition
from yoke_core.engines import done_transition_finalize
from yoke_core.engines import done_transition_github_sync
from yoke_core.engines.done_transition_result import TransitionResult


def _git(repo, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def _sha(repo, ref):
    return _git(repo, "rev-parse", ref).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test")
    _git(repo, "checkout", "-q", "-b", "main")
    (repo / "app.py").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-q", "-m", "seed")
    _git(repo, "push", "-q", "origin", "main")
    return repo, origin


def _stage_foreign_edit(repo: Path) -> None:
    (repo / "theirs.py").write_text("someone else's work\n", encoding="utf-8")
    _git(repo, "add", "theirs.py")


def _run_closeout(repo: Path, *, merge_ran: bool, calls: list[list[str]]):
    def run_git(args, *, cwd=None, capture=False):
        calls.append(list(args))
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
        )

    result = TransitionResult(item="YOK-1", old_status="implementing")
    step8 = done_transition_github_sync.Step8Result(0, "8", "")
    with (
        mock.patch.object(done_transition, "_run_git", run_git),
        mock.patch.object(done_transition, "_get_base_branch", return_value="main"),
        mock.patch.object(done_transition, "_apply_discovery_scan"),
        mock.patch.object(
            done_transition_github_sync, "apply_step_8", return_value=step8
        ),
        mock.patch.object(done_transition_finalize, "_announce_delivery"),
        mock.patch.object(
            done_transition_finalize, "format_workflow_route", return_value=""
        ),
        mock.patch(
            "yoke_core.engines.done_transition_snapshot.ensure_snapshot_for_item"
        ) as snapshot,
    ):
        done_transition_finalize._run_closeout(
            done_transition,
            result,
            item_id=1,
            title="t",
            old_status="implementing",
            workflow=None,
            repo_root=repo,
            merge_ran=merge_ran,
            ref="YOK-1",
            prune_lane=None,
        )
    return result, snapshot


def _assert_foreign_edit_untouched(repo, origin, *, head, origin_head):
    assert _sha(repo, "HEAD") == head
    assert _sha(origin, "main") == origin_head
    staged = _git(repo, "diff", "--cached", "--name-only").stdout.split()
    assert staged == ["theirs.py"]
    assert _git(repo, "log", "--all", "--format=%s").stdout.split("\n")[0] == "seed"


@pytest.mark.parametrize("merge_ran", [True, False])
def test_foreign_staged_edit_on_base_stays_staged_and_unpublished(
    checkout, monkeypatch, merge_ran
):
    repo, origin = checkout
    monkeypatch.chdir(repo)
    _stage_foreign_edit(repo)
    head, origin_head = _sha(repo, "HEAD"), _sha(origin, "main")
    calls: list[list[str]] = []

    _run_closeout(repo, merge_ran=merge_ran, calls=calls)

    _assert_foreign_edit_untouched(repo, origin, head=head, origin_head=origin_head)
    assert not [c for c in calls if c and c[0] in {"commit", "push", "pull"}]


def test_foreign_staged_edit_off_base_stays_on_its_branch(checkout, monkeypatch):
    repo, origin = checkout
    _git(repo, "checkout", "-q", "-b", "their-branch")
    monkeypatch.chdir(repo)
    _stage_foreign_edit(repo)
    head, origin_head = _sha(repo, "HEAD"), _sha(origin, "main")
    calls: list[list[str]] = []

    _run_closeout(repo, merge_ran=True, calls=calls)

    _assert_foreign_edit_untouched(repo, origin, head=head, origin_head=origin_head)
    assert _git(repo, "branch", "--show-current").stdout.strip() == "their-branch"
    assert _sha(repo, "main") == origin_head


def test_local_base_ahead_of_moved_origin_is_neither_pushed_nor_rebased(
    checkout, tmp_path, monkeypatch
):
    repo, origin = checkout
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    _git(other, "config", "user.email", "test@example.invalid")
    _git(other, "config", "user.name", "Test")
    (other / "upstream.py").write_text("moved\n", encoding="utf-8")
    _git(other, "add", "upstream.py")
    _git(other, "commit", "-q", "-m", "origin moved")
    _git(other, "push", "-q", "origin", "main")
    (repo / "local.py").write_text("local only\n", encoding="utf-8")
    _git(repo, "add", "local.py")
    _git(repo, "commit", "-q", "-m", "local only")
    monkeypatch.chdir(repo)
    head, origin_head = _sha(repo, "HEAD"), _sha(origin, "main")
    calls: list[list[str]] = []

    _run_closeout(repo, merge_ran=True, calls=calls)

    assert _sha(repo, "HEAD") == head
    assert _sha(origin, "main") == origin_head
    git_dir = Path(_git(repo, "rev-parse", "--absolute-git-dir").stdout.strip())
    assert not (git_dir / "rebase-merge").exists()
    assert not (git_dir / "rebase-apply").exists()
    assert not [c for c in calls if c and c[0] in {"push", "pull"}]


@pytest.mark.parametrize("merge_ran", [True, False])
def test_snapshot_prewarms_only_after_a_landing(checkout, monkeypatch, merge_ran):
    repo, _ = checkout
    monkeypatch.chdir(repo)

    _, snapshot = _run_closeout(repo, merge_ran=merge_ran, calls=[])

    if merge_ran:
        snapshot.assert_called_once_with("YOK-1")
    else:
        snapshot.assert_not_called()


def _verify(repo, calls):
    from yoke_core.engines import done_transition_merge_ops

    def run_git(args, *, cwd=None, capture=False):
        calls.append(list(args))
        return subprocess.run(
            ["git", *args], cwd=str(cwd) if cwd else None,
            capture_output=True, text=True,
        )

    with mock.patch.object(done_transition, "_run_git", run_git):
        return done_transition_merge_ops._verify_cwd_after_merge(
            False, "", repo, "main"
        )


def test_blocked_base_checkout_refuses_with_gits_error(checkout, monkeypatch, capsys):
    repo, _ = checkout
    _git(repo, "checkout", "-q", "-b", "their-branch")
    (repo / "app.py").write_text("their branch\n", encoding="utf-8")
    _git(repo, "commit", "-q", "-am", "their branch")
    (repo / "app.py").write_text("their unsaved edit\n", encoding="utf-8")
    _stage_foreign_edit(repo)
    monkeypatch.chdir(repo)
    calls: list[list[str]] = []

    assert _verify(repo, calls) is None

    err = capsys.readouterr().err
    assert "would be overwritten by checkout" in err
    assert "app.py" in err
    assert f"git -C {repo} checkout main" in err
    assert _git(repo, "branch", "--show-current").stdout.strip() == "their-branch"
    assert (repo / "app.py").read_text(encoding="utf-8") == "their unsaved edit\n"
    assert _git(repo, "diff", "--cached", "--name-only").stdout.split() == ["theirs.py"]
    assert _git(repo, "stash", "list").stdout == ""
    assert not [c for c in calls if "stash" in c or "master" in c]


def test_clean_switch_to_base_carries_staged_edit_without_stashing(
    checkout, monkeypatch
):
    repo, _ = checkout
    _git(repo, "checkout", "-q", "-b", "their-branch")
    _stage_foreign_edit(repo)
    monkeypatch.chdir(repo)
    calls: list[list[str]] = []

    assert _verify(repo, calls) == repo

    assert _git(repo, "branch", "--show-current").stdout.strip() == "main"
    assert _git(repo, "diff", "--cached", "--name-only").stdout.split() == ["theirs.py"]
    assert not [c for c in calls if "stash" in c]
