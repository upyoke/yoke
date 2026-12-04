"""A lane a dead merge left detached is put back; nothing unproven is discarded."""

from __future__ import annotations

import subprocess
import sys

import pytest

from runtime.api.domain.standalone_merge_simulation_support import git
from runtime.api.engines.direct_lane_test_support import make_landing
from yoke_core.domain import direct_lane_merge as lane_merge
from yoke_core.domain import lane_head_record
from yoke_core.domain import standalone_item_merge_lane as merge_lane
from yoke_core.engines.merge_worktree_direct_lane import interrupted_lane

_MERGE = """
import os, subprocess, sys
from yoke_core.domain import direct_lane_merge as merge
from yoke_core.domain import standalone_item_merge_git as reads
reads._git = lambda root, *a: subprocess.run(
    ["git", "-C", str(root), *a], capture_output=True, text=True)
lane, repo, stage = sys.argv[1:4]
git = lambda *a: subprocess.run(["git", "-C", lane, *a], check=True, capture_output=True)
merge.begin(lane, repo_root=repo, branch="finished", base_ref="origin/main")
if stage == "pending":
    git("merge", "--no-commit", "--no-ff", "origin/main")
elif stage != "detached":
    git("merge", "--no-edit", "origin/main")
if stage in ("sealed", "accepted"):
    sha = merge.seal(lane)
if stage == "accepted":
    git("push", "-q", "origin", sha + ":refs/heads/main")
print("ready", os.getpid(), flush=True)
sys.stdin.read()
"""


@pytest.fixture
def landing(monkeypatch, tmp_path):
    landing = make_landing(monkeypatch, tmp_path)
    landing.advance()
    git(landing.repo, "fetch", "-q", "origin")
    return landing


def _start(landing, stage: str) -> tuple[subprocess.Popen, int]:
    """The started child and the PID the merge itself runs as.

    The two can differ: a Windows venv python.exe can be a launcher.
    """
    child = subprocess.Popen(
        [sys.executable, "-c", _MERGE, str(landing.lane), str(landing.repo), stage],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    word, _, pid = child.stdout.readline().strip().partition(" ")
    if word != "ready":
        pytest.fail(child.communicate()[1])
    return child, int(pid)


def _crash(landing, stage: str) -> None:
    child, _pid = _start(landing, stage)
    child.kill()
    child.communicate()


def _item(landing) -> dict:
    return {
        "project": {"slug": "local-project"},
        "worktrees": [{
            "id": 1, "branch": "finished", "path": str(landing.lane),
            "commit_sha": git(landing.repo, "rev-parse", "finished"),
        }],
    }


@pytest.mark.parametrize("stage", ["detached", "pending", "merged", "sealed"])
def test_the_next_merge_restores_a_crashed_lane_before_reading_it(landing, stage):
    before = landing.state()
    _crash(landing, stage)
    assert git(landing.lane, "branch", "--show-current") == ""
    item = _item(landing)
    head, error = lane_head_record.local_lane_head(item["worktrees"][0])
    assert not head and error.startswith("direct_lane_interrupted:")
    assert "direct_lane_interrupted" in merge_lane.stale_head_note(item)

    same, error = merge_lane.refresh_recorded_head(item, lambda: (item, ""))
    assert not error and same is item
    assert landing.state() == before and not landing.recorded
    assert lane_merge.load(str(landing.lane)) is None


def test_a_crash_after_the_host_accepted_moves_the_lane_forward(landing, monkeypatch):
    _crash(landing, "accepted")
    landed = git(landing.remote, "rev-parse", "main")
    item = _item(landing)
    refreshed = {**item, "worktrees": [{**item["worktrees"][0], "commit_sha": landed}]}
    monkeypatch.setattr(
        lane_head_record, "record_lane_head", lambda *_a, expected_head, **_k: (
            "" if expected_head == landed else "wrong head"
        ),
    )
    found, error = merge_lane.refresh_recorded_head(item, lambda: (refreshed, ""))
    assert not error and merge_lane.merge_source_lane(found)["commit_sha"] == landed
    assert git(landing.lane, "branch", "--show-current") == "finished"
    assert git(landing.lane, "rev-parse", "HEAD") == landed
    assert git(landing.lane, "status", "--porcelain") == ""


def test_a_running_merge_is_left_alone(landing):
    child, pid = _start(landing, "sealed")
    try:
        held = landing.state()
        _item_, error = merge_lane.refresh_recorded_head(
            _item(landing), lambda: pytest.fail("the item was read again")
        )
        assert error.startswith("direct_lane_busy:") and f"(PID {pid})" in error
        assert interrupted_lane(str(landing.lane), fix=True) == ("", "")
        assert landing.state() == held
    finally:
        child.kill()
        child.communicate()


def test_doctor_reports_a_crashed_lane_and_fix_restores_it(landing):
    before = landing.state()
    _crash(landing, "sealed")
    crashed = landing.state()
    repaired, problem = interrupted_lane(str(landing.lane), fix=False)
    assert not repaired and "--fix" in problem
    assert landing.state() == crashed

    repaired, problem = interrupted_lane(str(landing.lane), fix=True)
    assert "Recovered" in repaired and not problem
    assert landing.state() == before
    assert interrupted_lane(str(landing.lane), fix=True) == ("", "")


def test_a_pending_merge_with_edits_is_kept(landing):
    _crash(landing, "pending")
    (landing.lane / "feature.txt").write_text("edited after the crash\n")
    before = landing.state()
    with pytest.raises(lane_merge.DirectLaneError, match="direct_lane_merge_pending"):
        lane_merge.recover(str(landing.lane))
    assert landing.state() == before
    assert (landing.lane / "feature.txt").read_text() == "edited after the crash\n"


def test_a_commit_made_after_the_crash_is_kept(landing):
    _crash(landing, "sealed")
    (landing.lane / "mine.txt").write_text("mine\n")
    git(landing.lane, "add", "mine.txt")
    git(landing.lane, "commit", "-q", "-m", "mine")
    mine = git(landing.lane, "rev-parse", "HEAD")
    with pytest.raises(lane_merge.DirectLaneError, match="direct_lane_unknown_commit") as raised:
        lane_merge.recover(str(landing.lane))
    assert mine in str(raised.value)
    assert git(landing.lane, "rev-parse", "HEAD") == mine

    # Its own recovery works: name the commit, return to the branch, rerun.
    git(landing.lane, "branch", "kept", mine)
    git(landing.lane, "checkout", "-q", "finished")
    assert "Recovered" in lane_merge.recover(str(landing.lane))
    assert git(landing.repo, "rev-parse", "kept") == mine
