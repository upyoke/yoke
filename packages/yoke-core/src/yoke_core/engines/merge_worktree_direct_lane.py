"""The merge engine's use of a detached lane for direct delivery."""

from __future__ import annotations

from yoke_core.domain import direct_lane_merge as lane_merge
from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.lane_published_candidates import note_published
from yoke_core.domain.merge_context import MergeContext
from yoke_core.engines.merge_worktree_base import target_ref


def _say(text: str) -> None:
    from yoke_core.engines import merge_worktree as mw

    # stdout carries it to the standalone boundary; stderr to the person.
    mw._print(text)
    mw._print(text, err=True)


def enter(ctx: MergeContext) -> int:
    """Detach the lane before anything is merged into it."""
    try:
        lane_merge.begin(
            ctx.worktree_path,
            repo_root=str(ctx.repo_root),
            branch=ctx.args.branch,
            base_ref=target_ref(ctx),
        )
    except lane_merge.DirectLaneError as exc:
        _say(str(exc))
        return 1
    ctx.direct_lane_open = True
    return 0


def seal(ctx: MergeContext) -> None:
    """Fix the commit the checks cover; delivery pushes exactly this one."""
    ctx.candidate_sha = lane_merge.seal(ctx.worktree_path)


def checked_commit_error(ctx: MergeContext) -> int:
    """Refuse when the checks ended on a commit other than the sealed one."""
    head = git.git_out(ctx.worktree_path, "rev-parse", "HEAD")
    if head == ctx.candidate_sha:
        return 0
    _say(
        f"direct_lane_candidate_changed: the checks began on {ctx.candidate_sha} but "
        f"{ctx.worktree_path} is now at {head}; nothing was pushed. Find what committed "
        "there during the checks, then rerun."
    )
    return 1


def publish_ref(ctx: MergeContext, head_sha: str) -> str:
    """What CI publishes as the lane branch.

    ``HEAD`` also saves the lane head. An undelivered candidate is published
    by its full SHA, which saves nothing, and is remembered before the push.
    """
    if not getattr(ctx, "direct_lane_open", False):
        return "HEAD"
    note_published(ctx.worktree_path, head_sha)
    return head_sha


def leave(ctx: MergeContext, *, landed: bool = False) -> str:
    """Put the lane back, or forward when ``landed``; return why it could not."""
    if not ctx.direct_lane_open:
        return ""
    ctx.direct_lane_open = False
    try:
        if not landed:
            lane_merge.keep_unsealed(ctx.worktree_path)
        lane_merge.settle(ctx.worktree_path, landed=landed)
    except (lane_merge.DirectLaneError, OSError) as exc:
        return str(exc)
    return ""


def leave_unfinished(ctx: MergeContext) -> None:
    """End a merge that stopped before delivery could report the lane itself."""
    if not ctx.direct_lane_open:
        return
    problem = leave(ctx)
    _say(
        problem
        or f"Nothing changed locally: {ctx.worktree_path} is back on {ctx.args.branch}."
    )


def interrupted_lane(lane: str, *, fix: bool) -> tuple[str, str]:
    """Doctor's answer for one lane: what it repaired, and what still needs work."""
    try:
        start = lane_merge.load(lane)
        if start is None or lane_merge.is_running(start):
            return "", ""
        if fix:
            return lane_merge.recover(lane), ""
        return "", lane_merge.open_refusal(lane)
    except (lane_merge.DirectLaneError, OSError) as exc:
        return "", str(exc)


__all__ = [
    "checked_commit_error",
    "enter",
    "interrupted_lane",
    "leave",
    "leave_unfinished",
    "publish_ref",
    "seal",
]
