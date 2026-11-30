"""Removing one lane's git record leaves every other record alone.

These drive real git in throwaway repositories. The worktree a person made
outside the managed folders is moved away while a lane is removed, then moved
back: Git must still work there, with its staged file and its commit on no
branch. A removal interrupted at each step finishes on retry.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.api.engines._merge_prune_test_helpers import _git, _repo
from yoke_core.engines import worktree_removal
from yoke_core.engines.worktree_removal import (
    TOMBSTONE_PREFIX,
    finish_tombstones,
    remove_worktree,
    tombstones,
)


class Interrupted(BaseException):
    """Stands in for the process dying at one step."""


def _listed(repo: Path) -> str:
    return _git(repo, "worktree", "list", "--porcelain").stdout


def _personal(repo: Path, path: Path) -> tuple[Path, str]:
    """A person's detached worktree, moved away; its commit is on no branch."""
    _git(repo, "worktree", "add", "--detach", str(path), "HEAD")
    (path / "own.txt").write_text("own\n", encoding="utf-8")
    _git(path, "add", "own.txt")
    _git(path, "commit", "-m", "on no branch")
    (path / "staged.txt").write_text("staged\n", encoding="utf-8")
    _git(path, "add", "staged.txt")
    head = _git(path, "rev-parse", "HEAD").stdout.strip()
    path.rename(path.with_name(f"{path.name}-away"))
    return path, head


def _assert_works_once_back(path: Path, head: str) -> None:
    path.with_name(f"{path.name}-away").rename(path)
    assert _git(path, "rev-parse", "HEAD").stdout.strip() == head
    assert _git(path, "status", "--porcelain").stdout == "A  staged.txt\n"
    assert _git(path, "show", ":staged.txt").stdout == "staged\n"


def test_removal_keeps_a_missing_personal_worktree(tmp_path: Path):
    repo, lane, _branch = _repo(tmp_path)
    personal, head = _personal(repo, tmp_path / "mine")

    result = remove_worktree(repo, lane)

    assert result.removed and not result.reason
    assert lane.as_posix() not in _listed(repo)
    _assert_works_once_back(personal, head)


@pytest.mark.parametrize("step", ["renamed", "record removed", "partly deleted"])
def test_an_interrupted_removal_finishes_without_touching_other_records(
    monkeypatch, tmp_path: Path, step: str
):
    repo, lane, _branch = _repo(tmp_path)
    personal, head = _personal(repo, tmp_path / "mine")

    def die(*_args, **_kwargs):
        raise Interrupted

    def die_partway(target):
        (Path(target) / "README.md").unlink()
        raise Interrupted

    if step == "renamed":
        monkeypatch.setattr(worktree_removal, "_finish", die)
    else:
        monkeypatch.setattr(
            worktree_removal.shutil,
            "rmtree",
            die if step == "record removed" else die_partway,
        )
    with pytest.raises(Interrupted):
        remove_worktree(repo, lane)
    monkeypatch.undo()
    assert len(tombstones(repo)) == 1
    assert (lane.as_posix() in _listed(repo)) == (step == "renamed")

    [result] = finish_tombstones(repo)

    assert result.removed and not result.reason
    assert tombstones(repo) == []
    assert lane.as_posix() not in _listed(repo)
    _assert_works_once_back(personal, head)


def _tombstone_without_record(monkeypatch, repo: Path, lane: Path) -> Path:
    def die(_target):
        raise Interrupted

    monkeypatch.setattr(worktree_removal.shutil, "rmtree", die)
    with pytest.raises(Interrupted):
        remove_worktree(repo, lane)
    monkeypatch.undo()
    [tombstone] = tombstones(repo)
    return tombstone


def test_a_record_name_reused_by_a_missing_personal_worktree_is_kept(
    monkeypatch, tmp_path: Path
):
    """Git reuses a freed record name, so a tombstone's link can go stale."""
    repo, lane, _branch = _repo(tmp_path)
    tombstone = _tombstone_without_record(monkeypatch, repo, lane)
    (tmp_path / "elsewhere").mkdir()
    personal, head = _personal(repo, tmp_path / "elsewhere" / lane.name)
    assert worktree_removal._admin_dir(tombstone).is_dir()

    [kept] = finish_tombstones(repo)

    assert not kept.removed and str(tombstone) in kept.reason
    _assert_works_once_back(personal, head)
    # Now that its folder shows whose record it is, the tombstone can go.
    assert [r.removed for r in finish_tombstones(repo)] == [True]
    assert tombstones(repo) == []
    assert _git(personal, "rev-parse", "HEAD").stdout.strip() == head


def test_a_new_lane_at_the_old_path_survives_the_retry(monkeypatch, tmp_path: Path):
    repo, lane, _branch = _repo(tmp_path)
    _tombstone_without_record(monkeypatch, repo, lane)
    _git(repo, "worktree", "add", "-b", "next", str(lane), "main")

    assert [r.removed for r in finish_tombstones(repo)] == [True]

    assert tombstones(repo) == []
    assert _git(lane, "branch", "--show-current").stdout.strip() == "next"


def test_a_tombstone_locked_after_its_rename_is_kept(tmp_path: Path):
    repo, lane, _branch = _repo(tmp_path)
    tombstone = lane.with_name(f"{TOMBSTONE_PREFIX}{lane.name}-dead")
    _git(repo, "worktree", "lock", "--reason", "held", str(lane))
    lane.rename(tombstone)

    [result] = finish_tombstones(repo)

    assert not result.removed and "unlock" in result.reason
    assert tombstone.is_dir()
    assert lane.as_posix() in _listed(repo)
