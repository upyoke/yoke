"""The interruption control kills a real removal, and a retry recovers."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from runtime.api.engines import tombstone_interruption_control as control
from runtime.api.engines._merge_prune_test_helpers import _git, _repo
from runtime.api.engines.test_worktree_record_removal import (
    _assert_works_once_back,
    _listed,
    _personal,
)
from yoke_core.engines.worktree_removal import finish_tombstones, tombstones


def _run(repo: Path, lane: Path, step: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, control.__file__, str(repo), str(lane), step],
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("step", control.STEPS)
def test_a_killed_removal_is_finished_by_a_retry(tmp_path: Path, step: str):
    repo, lane, _branch = _repo(tmp_path)
    _git(repo, "config", "yoke-test.throwaway", "true")
    personal, head = _personal(repo, tmp_path / "mine")

    killed = _run(repo, lane, step)

    assert killed.returncode == control.INTERRUPTED_EXIT, killed.stderr
    [tombstone] = tombstones(repo)
    assert not lane.exists()
    assert (lane.as_posix() in _listed(repo)) == (step == "renamed")
    assert (tombstone / ".gitignore").exists() == (step != "partly-deleted")
    [result] = finish_tombstones(repo)
    assert result.removed and not result.reason
    assert tombstones(repo) == [] and lane.as_posix() not in _listed(repo)
    _assert_works_once_back(personal, head)


def test_an_unmarked_repository_is_refused(tmp_path: Path):
    repo, lane, _branch = _repo(tmp_path)

    refused = _run(repo, lane, "renamed")

    assert refused.returncode == 2 and "refused" in refused.stderr
    assert lane.is_dir() and tombstones(repo) == []
