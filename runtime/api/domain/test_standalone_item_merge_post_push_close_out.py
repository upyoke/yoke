"""Close-out ordering behind pushed standalone commit conclusions."""

from __future__ import annotations

import pytest

import json
from pathlib import Path
from types import SimpleNamespace

from yoke_core.domain import direct_delivery
from yoke_core.domain import standalone_item_merge as merge_boundary
from yoke_core.domain import standalone_item_merge_landed as landed
from yoke_core.domain import standalone_item_merge_cli as merge_cli
from yoke_core.domain import standalone_item_merge_verify as verify
from yoke_core.domain import standalone_item_merge_post_push as post_push
from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain import standalone_post_push_policy as push_policy
from yoke_core.domain.project_github_auth_models import (
    GITHUB_AUTHORITY_INSTALLATION,
)
from yoke_core.engines import merge_worktree_post_local as local_merge
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from runtime.api.domain.merge_route_gate_stubs import admit_route_gates


@pytest.fixture(autouse=True)
def _connected_project(monkeypatch):
    monkeypatch.setattr(post_push, "github_merge_enabled", lambda _p: True)
    monkeypatch.setattr(push_policy, "project_ci_workflow_file", lambda _p: "ci.yml")


MERGE_SHA = "b" * 40
LANE_SHA = "a" * 40


def _wire_complete(monkeypatch, verdict):
    recorded = []
    monkeypatch.setattr(post_push.git, "git_out", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push, "verified_target_sha", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push, "verified_landing_identity", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push.git, "has_remote", lambda *_a: True)
    monkeypatch.setattr(
        merge_boundary, "stamp_merged_at", lambda _item, **_kwargs: None
    )
    monkeypatch.setattr(
        post_push.receipts,
        "record",
        lambda _item, receipt, **_kw: recorded.append(receipt) or "",
    )
    monkeypatch.setattr(post_push, "await_post_push_checks", lambda *_a: verdict)
    monkeypatch.setattr(post_push, "fast_forward_main_checkout", lambda *_a: "")
    return recorded


def _complete():
    return post_push.complete(
        item_id=7,
        branch="ITEM-7",
        target="main",
        repo_root="/repo",
        project="yoke",
        authority=GITHUB_AUTHORITY_INSTALLATION,
        commit_sha=LANE_SHA,
        touched=("changed.py",),
        already=False,
        resume_command="yoke merge item ITEM-7 --result fixed --verification green",
    )


def test_red_ci_records_the_run_and_preserves_the_lane(monkeypatch) -> None:
    run = post_push.CheckRun(
        name="release pin",
        status="completed",
        conclusion="failure",
        url="https://runs/failing",
    )
    recorded = _wire_complete(
        monkeypatch,
        post_push.PostPushVerdict("failed", runs=(run,)),
    )

    outcome = _complete()

    assert not outcome.ok
    assert outcome.merge_sha == MERGE_SHA
    assert "https://runs/failing" in outcome.error
    assert "yoke merge item ITEM-7" in outcome.error
    assert recorded[-1].check_runs == (run.evidence(),)


def test_green_ci_records_its_conclusion_without_retiring_the_lane(monkeypatch) -> None:
    run = post_push.CheckRun(
        name="suite",
        status="completed",
        conclusion="success",
        url="https://runs/green",
    )
    recorded = _wire_complete(
        monkeypatch,
        post_push.PostPushVerdict("passed", runs=(run,)),
    )

    outcome = _complete()

    assert outcome.ok
    assert recorded[-1].check_runs[0]["conclusion"] == "success"
    assert "Publication: target pushed; post-push checks passed." in outcome.output


def test_no_discovered_ci_leaves_lane_retirement_to_terminal_close_out(
    monkeypatch,
) -> None:
    recorded = _wire_complete(
        monkeypatch,
        post_push.PostPushVerdict("no_checks"),
    )

    outcome = _complete()

    assert outcome.ok
    assert len(recorded) == 1
    assert recorded[0].check_runs == ()
    assert (
        "Publication: target pushed; no post-push checks discovered." in outcome.output
    )


def test_refused_push_refuses_before_stamping_or_recording(monkeypatch) -> None:
    refusal = (
        "direct_push_refused: origin refused the push to main:\n"
        "denied: main is protected\n"
        "Nothing changed locally. Send it to review with "
        "`yoke merge item ITEM-7 --pr`, then rerun `yoke merge item ITEM-7`."
    )
    monkeypatch.setattr(merge_boundary.receipts, "load", lambda *_a, **_k: None)
    monkeypatch.setattr(merge_boundary.git, "branch_exists", lambda *_a: True)
    monkeypatch.setattr(merge_boundary.git, "current_base_ref", lambda *_a: "origin/main")
    monkeypatch.setattr(merge_boundary.git, "changed_files", lambda *_a: ("changed.py",))
    monkeypatch.setattr(merge_boundary.git, "is_ancestor", lambda *_a: False)
    monkeypatch.setattr(
        merge_boundary.receipts, "record_before_landing", lambda *_a, **_k: ""
    )
    monkeypatch.setattr(
        merge_boundary,
        "_run_merge_engine",
        lambda **_k: (
            direct_delivery.PUSH_REFUSED_EXIT_CODE,
            f"YOKE_DELIVERY_BASE={MERGE_SHA}\n{refusal}\nYOKE_REPO_ROOT=/repo\n",
        ),
    )
    monkeypatch.setattr(post_push.receipts, "record", lambda *_a, **_k: pytest.fail("no landing receipt"))
    failures = []
    monkeypatch.setattr(merge_boundary.receipts, "record_failure", lambda *_a, **k: failures.append(k) or "")
    monkeypatch.setattr(
        merge_boundary, "stamp_merged_at", lambda *_a, **_k: pytest.fail("no stamp")
    )
    monkeypatch.setattr(
        post_push, "complete", lambda **_k: pytest.fail("no close-out after a refusal")
    )
    outcome = merge_boundary.merge_standalone_branch(
        item_id=7, branch="ITEM-7", commit_sha=LANE_SHA, target="main",
        repo_root="/repo", project="yoke", resume_command="yoke merge item ITEM-7",
    )
    assert not outcome.ok and not outcome.pushed and not outcome.merge_sha
    assert outcome.exit_code == direct_delivery.PUSH_REFUSED_EXIT_CODE
    assert outcome.error == refusal
    assert "merge_candidate_not_landed" not in outcome.error
    # The refusal is kept as durable failure evidence, never as a landing.
    assert [(f["label"], f["phase"], f["reason"]) for f in failures] == [("direct_push_refused", "delivery", refusal)]


def test_no_remote_publication_stays_local_only(monkeypatch) -> None:
    monkeypatch.setattr(post_push.git, "git_out", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push, "verified_target_sha", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push, "verified_landing_identity", lambda *_a: MERGE_SHA)
    monkeypatch.setattr(post_push.git, "has_remote", lambda *_a: False)
    monkeypatch.setattr(
        merge_boundary, "stamp_merged_at", lambda _item, **_kwargs: None
    )
    monkeypatch.setattr(post_push.receipts, "record", lambda *_a, **_k: "")

    outcome = _complete()

    assert outcome.ok
    assert not outcome.pushed
    assert "Publication: no remote; merge remains local-only." in outcome.output
    assert outcome.warnings == ()


def test_cli_refusal_never_reaches_evidence_or_done_transition(
    monkeypatch,
    capsys,
) -> None:
    item = {
        "id": 7,
        "public_ref": "ITEM-7",
        "status": "reviewing-implementation",
        "workflow": {"id": "dash"},
        "project": {"slug": "yoke"},
        "worktrees": [{"branch": "ITEM-7", "path": "/repo/lane"}],
    }
    monkeypatch.setattr(merge_cli, "_resolve_item", lambda *_a: (item, ""))
    monkeypatch.setattr(merge_cli, "_session_holds_claim", lambda *_a: "")
    monkeypatch.setattr(landed, "landed_lane", lambda **_kw: None)
    monkeypatch.setattr(
        merge_cli,
        "_resolve_checkout",
        lambda *_a: (Path("/repo"), "main"),
    )
    admit_route_gates(monkeypatch)
    monkeypatch.setattr(verify, "qa_preflight", lambda *_a, **_k: (LANE_SHA, ""))
    monkeypatch.setattr(
        verify,
        "route_standalone_landing",
        lambda **_k: merge_boundary.StandaloneMergeOutcome(
            ok=False,
            exit_code=1,
            already_merged=False,
            commit_sha=LANE_SHA,
            merge_sha=MERGE_SHA,
            error="post-push CI failed (https://runs/failing); lane retained",
            warnings=("publication diagnostic",),
        ),
    )
    monkeypatch.setattr(
        merge_cli.close_out,
        "record_execution_evidence",
        lambda **_k: (_ for _ in ()).throw(AssertionError("no evidence write")),
    )
    monkeypatch.setattr(
        merge_cli.close_out,
        "transition_to_done",
        lambda **_k: (_ for _ in ()).throw(AssertionError("no done transition")),
    )

    result = merge_cli.run(
        [
            "ITEM-7",
            "--result",
            "fixed",
            "--verification",
            "green",
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert result == 1
    assert "https://runs/failing" in payload["error"]
    assert payload["warnings"] == ["publication diagnostic"]


def test_local_engine_defers_standalone_lane_removal(monkeypatch) -> None:
    removed = []
    printed = []
    parent = SimpleNamespace(
        _print=lambda msg="", **_k: printed.append(str(msg)),
        _run_git=lambda *_a, **_k: SimpleNamespace(
            returncode=0,
            stdout="",
            stderr="",
        ),
    )
    monkeypatch.setattr(local_merge, "_parent", lambda: parent)
    monkeypatch.setattr(local_merge, "_ensure_snapshot_for_project", lambda *_a: None)
    monkeypatch.setattr(local_merge, "_schema_refresh", lambda *_a: None)
    monkeypatch.setattr(local_merge, "_ensure_target_branch", lambda *_a: None)
    monkeypatch.setattr(
        local_merge,
        "_remove_lane",
        lambda *_a: removed.append("removed"),
    )
    delivered = []
    monkeypatch.setattr(
        "yoke_core.engines.merge_worktree_direct_delivery.deliver",
        lambda ctx: delivered.append(ctx.args.branch) or 0,
    )
    ctx = MergeContext(
        args=MergeArgs(branch="ITEM-7", target="main", standalone=True),
        repo_root="/repo",
        worktree_path="/repo/.worktrees/ITEM-7",
        yoke_repo_root="/repo",
    )

    assert local_merge.do_local_merge(ctx) == 0
    assert delivered == ["ITEM-7"]
    assert removed == []
    assert not any("skipping push/PR/CI" in line for line in printed)
    assert any("Direct delivery" in line for line in printed)


def test_true_local_merge_names_the_skipped_publication_pipeline(monkeypatch) -> None:
    printed = []
    parent = SimpleNamespace(
        _print=lambda msg="", **_k: printed.append(str(msg)),
        _run_git=lambda *_a, **_k: SimpleNamespace(
            returncode=0,
            stdout="",
            stderr="",
        ),
    )
    monkeypatch.setattr(local_merge, "_parent", lambda: parent)
    monkeypatch.setattr(local_merge, "_ensure_snapshot_for_project", lambda *_a: None)
    monkeypatch.setattr(local_merge, "_schema_refresh", lambda *_a: None)
    monkeypatch.setattr(local_merge, "_ensure_target_branch", lambda *_a: None)
    monkeypatch.setattr(local_merge, "_remove_lane", lambda *_a: None)
    ctx = MergeContext(
        args=MergeArgs(branch="ITEM-7", target="main", standalone=False),
        repo_root="/repo",
        worktree_path="/repo/.worktrees/ITEM-7",
        yoke_repo_root="/repo",
    )

    assert local_merge.do_local_merge(ctx) == 0
    assert any("skipping push/PR/CI pipeline" in line for line in printed)
    assert not any("Local Git integration" in line for line in printed)


def test_receipt_loader_preserves_observed_check_conclusions(monkeypatch) -> None:
    entry = {
        "branch": "ITEM-7",
        "target": "main",
        "commit_sha": LANE_SHA,
        "merge_sha": MERGE_SHA,
        "touched_files": ["changed.py"],
        "check_runs": [
            {
                "name": "suite",
                "status": "completed",
                "conclusion": "success",
                "url": "https://runs/green",
            }
        ],
    }
    monkeypatch.setattr(
        receipts,
        "call_dispatcher",
        lambda **_k: SimpleNamespace(
            success=True,
            result={"found": True, "entry": entry},
        ),
    )

    receipt = receipts.load("ITEM-7", "ITEM-7", "main")

    assert receipt is not None
    assert receipt.check_runs[0]["conclusion"] == "success"
