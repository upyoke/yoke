"""What a review landing does next, and how its landing is proven."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from yoke_contracts.review_request import (
    CHECKS_FAILED,
    CHECKS_PENDING,
    CLOSED,
    MERGED,
    OPEN,
    RecordedRequest,
    ReviewHostError,
    ReviewRequest,
)
from yoke_core.domain import review_landing as review
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from yoke_core.domain.merge_landing_proof import LandingUnverified

SUBMITTED = "a" * 40
OLD = "b" * 40
READY = ReviewRequest(
    provider="gh", number="7", url="https://host/pull/7", source="lane", target="main",
    head_sha=SUBMITTED, state=OPEN, approved_head=True, checks="passed", can_merge=True,
)


def _verdict(**changes) -> review.Verdict:
    return review.evaluate(replace(READY, **changes), SUBMITTED, command="yoke merge item X-1")


def test_an_approved_green_request_merges():
    assert _verdict().action == review.MERGE


@pytest.mark.parametrize(
    "changes,action,label",
    [
        ({"approved_head": False}, review.WAIT, "review_waiting:"),
        ({"review_required": True}, review.WAIT, "review_waiting:"),
        ({"changes_requested": ("ana",)}, review.WAIT, "review_changes_requested: ana"),
        ({"draft": True}, review.WAIT, "review_waiting:"),
        ({"checks": CHECKS_PENDING}, review.WAIT, "review_waiting: required checks"),
        ({"checks": CHECKS_FAILED, "failed_checks": ("check=failure",)}, review.REFUSE,
         "review_checks_failed:"),
        ({"can_merge": False}, review.WAIT, "review_maintainer_must_merge:"),
        ({"blocker": "discussions_not_resolved"}, review.WAIT, "discussions_not_resolved"),
        ({"state": CLOSED}, review.REFUSE, "review_request_closed:"),
        ({"behind": True}, review.INTEGRATE, "review_target_moved:"),
        ({"conflicted": True}, review.INTEGRATE, "conflicts with main"),
    ],
)
def test_anything_short_of_ready_waits_or_refuses(changes, action, label):
    verdict = _verdict(**changes)
    assert verdict.action == action
    assert verdict.message.startswith(label) or label in verdict.message
    assert "yoke merge item X-1" in verdict.message


def test_an_approval_of_an_earlier_commit_does_not_count():
    # The host moved to a new head: approving the old one cannot land it.
    verdict = review.evaluate(replace(READY, head_sha=SUBMITTED), OLD, command="c")
    assert verdict.action == review.REFUSE
    assert verdict.message.startswith("review_head_moved:")
    assert OLD[:12] in verdict.message and SUBMITTED[:12] in verdict.message


def test_a_merged_request_closes_out():
    assert _verdict(state=MERGED).action == review.LANDED


def test_a_recorded_request_belongs_to_its_host_and_identity():
    recorded = RecordedRequest("gh", "7", "u", "lane", "main", SUBMITTED).payload()
    host = type("Host", (), {"provider": "gh"})()
    assert review.recorded(recorded, host, "lane", "main").number == "7"
    assert review.recorded(recorded, host, "other", "main") is None
    assert review.recorded({**recorded, "provider": "glab"}, host, "lane", "main") is None
    assert review.recorded({}, host, "lane", "main") is None


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.email=t@e", "-c", "user.name=T", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def squashed(tmp_path):
    """A lane squashed onto origin's main: the lane head is not an ancestor."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    root = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(root)], check=True)
    (root / "a.txt").write_text("a")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "push", "-q", "origin", "HEAD:main")
    _git(root, "checkout", "-q", "-b", "lane")
    (root / "b.txt").write_text("b")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "lane")
    lane = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--squash", "lane")
    _git(root, "commit", "-q", "-m", "squash")
    _git(root, "push", "-q", "origin", "main")
    return root, lane, _git(root, "rev-parse", "HEAD")


def test_a_squash_landing_is_proven_by_the_commit_the_host_landed(squashed):
    root, lane, landed = squashed
    merged = replace(READY, head_sha=lane, state=MERGED, merge_sha=landed, squash=True)
    assert review.prove(str(root), merged, lane, "main") == landed


def test_a_merge_of_another_commit_or_target_is_not_proof(squashed):
    root, lane, landed = squashed
    merged = replace(READY, head_sha=OLD, state=MERGED, merge_sha=landed)
    with pytest.raises(LandingUnverified, match="review_landing_identity_mismatch"):
        review.prove(str(root), merged, lane, "main")
    with pytest.raises(LandingUnverified, match="review_landing_unproven"):
        review.prove(str(root), replace(merged, head_sha=lane, state=OPEN), lane, "main")


def test_a_landed_commit_missing_from_the_fetched_target_is_not_proof(squashed):
    root, lane, _landed = squashed
    merged = replace(READY, head_sha=lane, state=MERGED, merge_sha=lane)
    with pytest.raises(LandingUnverified):
        review.prove(str(root), merged, lane, "main")


def test_no_review_sign_in_refuses_with_the_ways_forward(monkeypatch):
    monkeypatch.delenv("YOKE_REST_FAKE_DIR", raising=False)

    class Port:
        @staticmethod
        def review_sign_in(_root):
            return {"kind": "own", "note": "gh is not installed"}

    monkeypatch.setattr(review, "get_credentialed_git", lambda: Port)
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r")
    with pytest.raises(ReviewHostError) as refused:
        review.host_for(ctx)
    assert refused.value.reason == "review_route_unavailable"
    assert "gh is not installed" in str(refused.value)
    assert "Install `gh`" in str(refused.value) and "Nothing changed" in str(refused.value)


@pytest.mark.parametrize("kind", ["gh", "glab"])
def test_the_developers_tool_hosts_the_review(monkeypatch, kind):
    monkeypatch.delenv("YOKE_REST_FAKE_DIR", raising=False)
    hosts = []

    class Port:
        @staticmethod
        def review_sign_in(_root):
            return {"kind": kind, "note": ""}

        @staticmethod
        def review_host(root, chosen):
            hosts.append((root, chosen))
            return "host"

    monkeypatch.setattr(review, "get_credentialed_git", lambda: Port)
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r")
    assert review.host_for(ctx) == "host"
    assert hosts == [("/r", kind)]
