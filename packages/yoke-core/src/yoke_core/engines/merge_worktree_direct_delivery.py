"""Standalone direct delivery: push the landed merge, then move local main.

The engine has already merged the fetched target and run its checks on the
lane's detached HEAD. This step offers that exact commit to the host and
builds nothing: a target that moved since is a retry, never an unchecked
merge. Only after the host accepts it do the local default branch and the
lane branch fast-forward. Every refusal first returns the lane to where it
started, and says nothing changed only once that is verified.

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
from yoke_core.engines.merge_worktree_direct_lane import leave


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
    """Push the checked commit and only then fast-forward. Returns the engine exit code."""
    from yoke_core.engines.main_checkout_sync import fast_forward_main_checkout
    from yoke_core.engines.merge_worktree_recorded_source import (
        record_lane_head_after_merge,
    )

    mw = _parent()
    _print = mw._print
    args = ctx.args
    repo_root = str(ctx.repo_root)
    command = args.resume_command or f"yoke merge item {args.branch}"
    candidate = ctx.candidate_sha
    remote = git.has_remote(repo_root)
    base_ref = f"origin/{args.target}" if remote else args.target

    def refuse(label: str, text: str, recovery: str, code: int = 1) -> int:
        # The lane goes back first, so the answer reports what was verified.
        problem = leave(ctx)
        unchanged = (
            f"Local {args.target} did not change, but the lane needs attention: {problem}"
            if problem
            else "Nothing changed locally."
        )
        return _refuse(label, f"{text}\n{unchanged} {recovery}", code)

    base = git.git_out(repo_root, "rev-parse", "--verify", f"{base_ref}^{{commit}}")
    if not base:
        # The engine already fetched; fetch again only to name why it failed.
        fetched = git._git(repo_root, "fetch", "origin", args.target)
        detail = (fetched.stderr or fetched.stdout or "").strip()
        return refuse(
            "direct_fetch_failed",
            f"cannot read {base_ref}: {detail or 'the target does not exist'}",
            f"Fix the cause named above, then rerun `{command}`.",
        )
    if not git.is_ancestor(repo_root, base, candidate):
        # Another session fetched a newer target during the checks. Merging it
        # now would deliver a commit nothing checked.
        checked = git.git_out(repo_root, "merge-base", candidate, base)
        _print(f"{BASE_MARKER}{checked}")
        return refuse(
            "merge_target_moved",
            f"{base_ref} moved past {checked[:12]} during this merge's checks; "
            "nothing was pushed.",
            f"Fetch {args.target}. Refresh the lane, re-verify, then rerun `{command}`.",
            TARGET_MOVED_EXIT_CODE,
        )
    _print(f"{BASE_MARKER}{base}")
    if not remote:
        landed = delivery.apply_locally(
            repo_root, target=args.target, candidate=candidate, base=base
        )
        if landed.status != delivery.DELIVERED:
            return refuse(
                "merge_local_apply_failed", landed.message,
                f"Fix it, then rerun `{command}`.",
            )
        _print(f"{DELIVERED_MARKER}{candidate}")
        _print(f"Landed {args.branch} on local {args.target} (no remote) at {candidate[:12]}.")
    else:
        _print(f"Pushing {candidate[:12]} to origin {args.target}...")
        sent = delivery.push(
            repo_root, target=args.target, candidate=candidate, base=base
        )
        if sent.status == delivery.MOVED:
            return refuse(
                "merge_target_moved",
                f"origin/{args.target} moved past {base[:12]} while this merge "
                f"was checked and pushed ({sent.message}); the host took nothing.",
                f"Fetch {args.target}. Refresh the lane, re-verify, then rerun `{command}`.",
                TARGET_MOVED_EXIT_CODE,
            )
        if sent.status == delivery.REFUSED:
            return refuse(
                "direct_push_refused",
                f"origin refused the push to {args.target}:\n{sent.message}",
                review_recovery(command),
                PUSH_REFUSED_EXIT_CODE,
            )
        if sent.status != delivery.DELIVERED:
            return refuse(
                "direct_push_failed",
                f"pushing to origin {args.target} failed: {sent.message}",
                f"Fix the cause named above, then rerun `{command}`.",
            )
        _print(f"{DELIVERED_MARKER}{candidate}")
        _print(f"origin accepted {candidate[:12]} as {args.target}.")
        warning = fast_forward_main_checkout(repo_root, args.target)
        if warning:
            _print(f"WARNING: {warning}", err=True)
    # The landing stands whatever happens to the lane from here on.
    if problem := leave(ctx, landed=True):
        _print(f"WARNING: {args.target} landed; {problem}", err=True)
    else:
        record_lane_head_after_merge(ctx)
    return 0


__all__ = [
    "deliver",
    "review_recovery",
]
