"""Review landing for merge-worktree: the team's review decides the merge.

A lane that is not merged locally lands through the project's merge queue
when it declares one, and otherwise through review
(:mod:`yoke_core.engines.merge_worktree_review`): only the lane branch is
published, and it merges once the submitted commit is approved.
"""

from __future__ import annotations

from yoke_core.domain.merge_context import MergeContext
from yoke_core.engines.merge_worktree_cleanup import _post_merge_cleanup
from yoke_core.engines.merge_worktree_queue_landing import queue_lane_landing
from yoke_core.engines.merge_worktree_review import submit_review


def _parent():
    from yoke_core.engines import merge_worktree as _mw

    return _mw


def do_review_landing(ctx: MergeContext) -> int:
    """Land the integrated lane through the queue or through review."""
    mw = _parent()
    unique = mw._run_git(
        ["log", f"origin/{ctx.args.target}..{ctx.args.branch}", "--oneline"],
        cwd=ctx.repo_root,
        capture=True,
    )
    if not unique.stdout.strip():
        mw._print("No unique commits after rebase — nothing to merge. Cleaning up.")
        return _post_merge_cleanup(ctx, no_changes=True, pr_num="")
    queued = queue_lane_landing(ctx)
    if queued is not None:
        if queued.exit_code is not None:
            return queued.exit_code
        return _post_merge_cleanup(ctx, no_changes=False, pr_num=queued.pr_num)
    return submit_review(ctx)


__all__ = ["do_review_landing"]
