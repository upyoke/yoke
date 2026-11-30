"""Standalone direct delivery: push the landed merge, then move local main.

The engine has already integrated the fetched target into the lane and run
its checks. This step builds the candidate on ``origin/<target>``, offers it
to the host, and only after the host accepts it fast-forwards the local
default branch. Every refusal leaves the developer's branches exactly as
they were and says so.

The boundary that called the engine reads two exit codes: one for a target
that moved under the push (it may refresh and retry), one for a host that
refused the push (the person decides what happens next). The refusal line
is printed on stdout too, prefixed by its label, so the boundary can quote
it as the merge's error.
"""

from __future__ import annotations

from yoke_core.domain import direct_delivery as delivery
from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.direct_delivery import (
    BASE_MARKER,
    DELIVERED_MARKER,
    PUSH_REFUSED_EXIT_CODE,
    TARGET_MOVED_EXIT_CODE,
)
from yoke_core.domain.merge_context import MergeContext


def _parent():
    from yoke_core.engines import merge_worktree as _mw

    return _mw


def review_recovery(command: str) -> str:
    """The three ways forward when the host will not take a direct push."""
    return (
        f"Send it to review with `{command} --pr`, open a pull or merge request "
        "yourself with `gh pr create` or `glab mr create`, or merge it on the "
        f"host yourself; then rerun `{command}`."
    )


def _refuse(label: str, text: str, code: int) -> int:
    mw = _parent()
    line = f"{label}: {text}"
    # stdout carries it to the standalone boundary; stderr to the person.
    mw._print(line)
    mw._print(line, err=True)
    return code


def deliver(ctx: MergeContext) -> int:
    """Build, push and only then fast-forward. Returns the engine exit code."""
    from yoke_core.engines.main_checkout_sync import fast_forward_main_checkout

    mw = _parent()
    _print = mw._print
    args = ctx.args
    repo_root = str(ctx.repo_root)
    command = args.resume_command or f"yoke merge item {args.branch}"
    lane_sha = git.head_of(repo_root, args.branch)
    if not lane_sha:
        return _refuse(
            "merge_lane_unreadable",
            f"cannot read {args.branch} in {repo_root}; nothing changed. Restore the "
            f"lane branch, then rerun `{command}`.",
            1,
        )
    remote = git.has_remote(repo_root)
    base_ref = f"origin/{args.target}" if remote else args.target
    built = delivery.build_candidate(
        repo_root, branch=args.branch, lane_sha=lane_sha, base_ref=base_ref,
        target=args.target,
    )
    if built.status == delivery.CONFLICT:
        return _refuse(
            "merge_conflict",
            f"{built.message}; nothing changed. Refresh the lane onto {base_ref}, "
            f"resolve the conflict, then rerun `{command}`.",
            1,
        )
    if built.status != delivery.BUILT and remote and not git.git_out(
        repo_root, "rev-parse", "--verify", base_ref
    ):
        # The engine fetched before its checks and built on that fetch, so a
        # target that moved later is a rejected push, never an unverified
        # merge. Fetch again here only to name why the target is unreadable.
        fetched = git._git(repo_root, "fetch", "origin", args.target)
        if fetched.returncode != 0:
            detail = (fetched.stderr or fetched.stdout or "").strip()
            return _refuse(
                "direct_fetch_failed",
                f"fetching origin {args.target} failed: {detail}\nNothing changed. "
                f"Fix the cause named above, then rerun `{command}`.",
                1,
            )
    if built.status != delivery.BUILT:
        return _refuse(
            "merge_build_failed",
            f"{built.message}; nothing changed. Fix it, then rerun `{command}`.", 1,
        )
    _print(f"{BASE_MARKER}{built.base}")
    if not remote:
        landed = delivery.apply_locally(
            repo_root, target=args.target, candidate=built.sha, base=built.base
        )
        if landed.status != delivery.DELIVERED:
            return _refuse(
                "merge_local_apply_failed",
                f"{landed.message}; nothing changed. Fix it, then rerun `{command}`.", 1,
            )
        _print(f"{DELIVERED_MARKER}{built.sha}")
        _print(f"Landed {args.branch} on local {args.target} (no remote) at {built.sha[:12]}.")
    else:
        _print(f"Pushing {built.sha[:12]} to origin {args.target}...")
        sent = delivery.push(
            repo_root, target=args.target, candidate=built.sha, base=built.base
        )
        if sent.status == delivery.MOVED:
            return _refuse(
                "merge_target_moved",
                f"origin/{args.target} moved past {built.base[:12]} while this merge "
                f"was built ({sent.message}); nothing changed locally or on the host. "
                f"Refresh the lane, re-verify, then rerun `{command}`.",
                TARGET_MOVED_EXIT_CODE,
            )
        if sent.status == delivery.REFUSED:
            return _refuse(
                "direct_push_refused",
                f"origin refused the push to {args.target}:\n{sent.message}\n"
                f"Nothing changed locally. {review_recovery(command)}",
                PUSH_REFUSED_EXIT_CODE,
            )
        if sent.status != delivery.DELIVERED:
            return _refuse(
                "direct_push_failed",
                f"pushing to origin {args.target} failed: {sent.message}\nNothing "
                "changed locally. Fix the cause named above, then rerun "
                f"`{command}`.",
                1,
            )
        _print(f"{DELIVERED_MARKER}{built.sha}")
        _print(f"origin accepted {built.sha[:12]} as {args.target}.")
        warning = fast_forward_main_checkout(repo_root, args.target)
        if warning:
            _print(f"WARNING: {warning}", err=True)
    return 0


__all__ = [
    "deliver",
    "review_recovery",
]
