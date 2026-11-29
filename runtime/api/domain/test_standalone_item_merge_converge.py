"""What close-out records for a lane whose work the base branch already has."""

from __future__ import annotations

import pytest

from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain import standalone_item_merge_converge as converging
from yoke_core.domain import standalone_item_merge_landed as landed

LANE_SHA = "1" * 40
MERGE_SHA = "2" * 40


@pytest.fixture(autouse=True)
def disconnected(monkeypatch):
    monkeypatch.setattr(converging, "github_merge_enabled", lambda _p: False)


def _refuse_pushes(monkeypatch):
    """Converging only reads: the engine is the one step that pushes."""
    real = converging.git._git

    def git(repo_root, *args):
        if args[:1] == ("push",):
            pytest.fail(f"converge pushed: {args}")
        return real(repo_root, *args)

    monkeypatch.setattr(converging.git, "_git", git)


def test_converging_records_the_merge_identity_a_retry_reads(monkeypatch):
    recorded: list[receipts.MergeReceipt] = []
    monkeypatch.setattr(converging, "stale_unlanded_work", lambda **_k: "")
    monkeypatch.setattr(converging, "verified_target_sha", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(converging, "verified_landing_identity", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(converging, "fast_forward_main_checkout", lambda *_a: "")
    monkeypatch.setattr(landed.git, "has_remote", lambda *_a: True)
    monkeypatch.setattr(landed.git, "fetch_target", lambda *_a: None)
    monkeypatch.setattr(landed.git, "is_ancestor", lambda *_a: True)
    _refuse_pushes(monkeypatch)
    monkeypatch.setattr(
        landed.receipts,
        "record",
        lambda _item, receipt, **_k: recorded.append(receipt) or "",
    )
    stamped: list[int] = []
    monkeypatch.setattr(
        "yoke_core.domain.standalone_item_merge.stamp_merged_at",
        lambda item_id, **_kwargs: stamped.append(item_id) or None,
    )
    outcome = converging.converge(
        item_id=7,
        project="yoke",
        repo_root="/repo",
        lane=landed.LandedLane(
            branch="ITEM-1",
            target="main",
            commit_sha=LANE_SHA,
            merge_sha=MERGE_SHA,
            touched_files=("feature.py",),
            source="lane branch",
        ),
    )
    assert outcome.ok and outcome.already_merged and outcome.merge_sha == MERGE_SHA
    assert stamped == [7] and recorded[0].merge_sha == MERGE_SHA
    assert any("already landed" in warning for warning in outcome.warnings)


def test_converge_refuses_new_commits_without_recording(monkeypatch):
    stamped: list[int] = []
    monkeypatch.setattr(
        converging,
        "stale_unlanded_work",
        lambda **_k: "file a fresh work item",
    )
    monkeypatch.setattr(
        "yoke_core.domain.standalone_item_merge.stamp_merged_at",
        lambda item_id, **_kwargs: stamped.append(item_id),
    )
    outcome = converging.converge(
        item_id=7,
        project="yoke",
        repo_root="/repo",
        lane=landed.LandedLane(
            branch="ITEM-1",
            target="main",
            commit_sha=LANE_SHA,
            merge_sha=MERGE_SHA,
            source="lane branch",
        ),
    )
    assert not outcome.ok and "fresh work item" in outcome.error and stamped == []


def test_converging_refuses_a_landing_that_never_reached_origin(monkeypatch):
    from yoke_core.domain.merge_landing_proof import LandingUnverified

    monkeypatch.setattr(converging, "stale_unlanded_work", lambda **_k: "")
    monkeypatch.setattr(landed.git, "has_remote", lambda *_a: True)
    monkeypatch.setattr(landed.git, "fetch_target", lambda *_a: None)
    monkeypatch.setattr(landed.git, "is_ancestor", lambda *_a: False)
    refusal = (
        "merge_candidate_not_landed: refs/remotes/origin/main does not contain "
        "the candidate; publish it through the governed merge command"
    )

    def proof(*_a):
        raise LandingUnverified(refusal)

    monkeypatch.setattr(converging, "verified_target_sha", proof)
    _refuse_pushes(monkeypatch)
    failures = []
    monkeypatch.setattr(
        landed.receipts, "record_failure", lambda _i, **kw: failures.append(kw) or ""
    )
    monkeypatch.setattr(
        landed.receipts, "record", lambda *_a, **_k: pytest.fail("no landing receipt")
    )
    monkeypatch.setattr(
        "yoke_core.domain.standalone_item_merge.stamp_merged_at",
        lambda *_a, **_k: pytest.fail("no landing stamp"),
    )
    outcome = converging.converge(
        item_id=7,
        project="yoke",
        repo_root="/repo",
        lane=landed.LandedLane(
            branch="ITEM-1",
            target="main",
            commit_sha=LANE_SHA,
            merge_sha=MERGE_SHA,
            source="merge receipt",
        ),
    )
    assert not outcome.ok and outcome.pushed is False and not outcome.merge_sha
    assert outcome.error == refusal
    assert failures[0]["label"] == "merge_landing_unverified"
    assert failures[0]["phase"] == "convergence"


@pytest.mark.parametrize("workflow", ["ci.yml", "", None])
@pytest.mark.parametrize("kind", ["passed", "failed", "timed_out", "unreadable"])
def test_retry_rechecks_post_push_on_the_landing(monkeypatch, kind, workflow):
    from yoke_core.domain.project_github_auth_models import GITHUB_AUTHORITY_INSTALLATION

    from yoke_core.domain import standalone_post_push_policy as policy

    def declaration(_project):
        if workflow is None:
            raise RuntimeError("CI declaration unavailable")
        return workflow

    monkeypatch.setattr(policy, "project_ci_workflow_file", declaration)
    run = converging.post_push.CheckRun("suite", "completed", "failure", "https://run/red")
    recorded = []
    seen = []
    monkeypatch.setattr(converging, "stale_unlanded_work", lambda **_k: "")
    monkeypatch.setattr(converging, "verified_target_sha", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(converging, "verified_landing_identity", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(converging.git, "has_remote", lambda *_a: True)
    monkeypatch.setattr(converging, "github_merge_enabled", lambda _p: True)
    monkeypatch.setattr(converging.receipts, "record", lambda _i, receipt: recorded.append(receipt) or "")
    monkeypatch.setattr(converging, "fast_forward_main_checkout", lambda *_a: "")
    monkeypatch.setattr(
        "yoke_core.domain.standalone_item_merge.stamp_merged_at", lambda *_a, **_k: ""
    )
    def checks(*args):
        seen.append(args)
        return converging.post_push.PostPushVerdict(kind, runs=(run,))
    monkeypatch.setattr(converging.post_push, "await_post_push_checks", checks)
    def read(*args):
        seen.append(args)
        return (run,), ""
    monkeypatch.setattr(converging.post_push, "read_check_runs", read)
    outcome = converging.converge(
        item_id=7, project="example", repo_root="/repo", public_ref="ITEM-7",
        lane=landed.LandedLane(branch="lane", target="main", commit_sha=LANE_SHA),
    )
    assert seen == [("example", MERGE_SHA, GITHUB_AUTHORITY_INSTALLATION)]
    assert outcome.ok is (kind == "passed" or workflow == "")
    assert recorded[-1].check_runs == (run.evidence(),)
    if workflow == "":
        assert any("do not gate close-out" in note for note in outcome.warnings)
    if workflow is None:
        assert any("retaining the post-push CI gate" in note for note in outcome.warnings)
    assert outcome.already_merged
    if kind != "passed" and workflow != "":
        assert "yoke merge item ITEM-7" in outcome.error
