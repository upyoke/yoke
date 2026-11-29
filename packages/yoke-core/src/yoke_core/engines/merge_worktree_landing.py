"""Record integration-lane landings before their retry checkout is retired."""

from __future__ import annotations

from types import SimpleNamespace

from yoke_core.domain.item_landings_close_out import close_out_lane
from yoke_core.domain.item_merge_receipts import landing_merge_commit
from yoke_core.domain.merge_context import MergeContext


def record_worktree_landing(
    ctx: MergeContext, *, candidate_sha: str, target_sha: str, pr_num: str = ""
) -> bool:
    """Reuse item close-out's recorder; standalone close-out owns its own write."""
    if ctx.args.standalone or not ctx.epic_id:
        return True
    from yoke_core.engines import merge_worktree as mw

    try:
        merge_sha = ctx.review_landed_sha or landing_merge_commit(
            ctx.repo_root, target_sha, candidate_sha
        )
        _, note = close_out_lane(
            item_id=ctx.epic_id,
            branch=ctx.args.branch,
            target=ctx.args.target,
            repo_root=ctx.repo_root,
            outcome=SimpleNamespace(
                commit_sha=candidate_sha,
                merge_sha=merge_sha or candidate_sha,
                touched_files=ctx.branch_changed_files,
                pr_num=pr_num,
            ),
        )
    except Exception as exc:
        note = str(exc)
    if note:
        mw._print(
            f"item_landing_record_failed: landing is proven but bookkeeping "
            f"failed: {note}. Preserve the lane and retry the same merge-worktree "
            "command to record the landing and release its claims.",
            err=True,
        )
        return False
    return True


def record_existing_landing(ctx: MergeContext, candidate_sha: str, target: str) -> int:
    """Converge a previous successful merge whose bookkeeping was interrupted."""
    if ctx.args.standalone or not ctx.epic_id:
        return 0
    from yoke_core.engines import merge_worktree as mw

    pr_num = ""
    if ctx.args.local_merge:
        tip = mw._run_git(["rev-parse", target], cwd=ctx.repo_root, capture=True)
        if tip.returncode:
            mw._print(
                "item_landing_target_unreadable: cannot resolve the proven target; "
                "restore the target ref and retry merge-worktree. Preserve the lane.",
                err=True,
            )
            return 5
        target_sha = tip.stdout.strip()
    else:
        from yoke_core.domain.merge_landing_proof import (
            LandingUnverified,
            verified_target_sha,
        )

        try:
            target_sha = verified_target_sha(
                ctx.repo_root, ctx.args.target, candidate_sha
            )
        except LandingUnverified as exc:
            mw._print(str(exc), err=True)
            return 1
        # A queue landing re-entered after its landing notice still owes the
        # queue close-out (merge-group CI evidence, receipt, landing stamp);
        # the route converges on the recorded landing without re-arming.
        from yoke_core.engines.merge_worktree_queue_landing import (
            queue_lane_landing,
        )

        queued = queue_lane_landing(ctx)
        if queued is not None:
            if queued.exit_code is not None:
                return queued.exit_code
            pr_num = queued.pr_num
    return (
        0
        if record_worktree_landing(
            ctx, candidate_sha=candidate_sha, target_sha=target_sha, pr_num=pr_num
        )
        else 5
    )
