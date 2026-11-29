"""Land a lane through the team's review: submit it, wait, merge it pinned.

Review publishes only the lane branch. It opens the pull or merge request,
or reuses the one already open, on the sign-in the repository selects (the
Yoke GitHub App, ``gh`` or ``glab``), and records it on the item's merge
receipt with the commit it submitted. It then asks the host about that
commit (:mod:`yoke_core.domain.review_landing`): an approved, green request
is merged naming the submitted commit; anything else exits
:data:`~yoke_core.domain.review_landing.REVIEW_WAITING_EXIT_CODE` with what
it waits on, leaving the item in review with its lane and claims held.

Rerunning the merge resumes the request it recorded without rebuilding the lane
while the lane head is still the submitted commit, so an approval is never
lost to a needless rebase; it integrates the target again only when the
host says the request is behind or conflicts. A merged request closes out
from the host's own record, proven on a fresh fetch, so a squash landing
closes as surely as a merge commit, and a rerun after close-out closes once.
"""

from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from typing import Optional

from yoke_contracts.review_request import (
    MERGE_DONE,
    MERGE_HEAD_MOVED,
    MERGE_NOT_ALLOWED,
    MERGED,
    ReviewHost,
    ReviewHostError,
    ReviewRequest,
)

from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain import review_landing as review
from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.merge_context import MergeContext
from yoke_core.domain.merge_landing_proof import LandingUnverified


def _mw():
    from yoke_core.engines import merge_worktree as mw

    return mw


def _command(ctx: MergeContext) -> str:
    if ctx.args.resume_command:
        return ctx.args.resume_command
    if ctx.epic_id:
        from yoke_core.engines.merge_worktree_queue_landing import resume_command

        return resume_command(ctx)
    return f"yoke merge item {ctx.args.branch}"


def _item(ctx: MergeContext) -> str:
    return str(ctx.item_id or ctx.epic_id or "")


def _say(text: str) -> None:
    # stdout carries it to the standalone boundary; stderr to the person.
    _mw()._print(text)
    _mw()._print(text, err=True)


def _refuse(text: str) -> int:
    _say(text)
    return 1


def _host_refusal(exc: ReviewHostError) -> str:
    label = exc.reason if exc.reason.startswith("review_") else f"review_host_refused: {exc.reason}"
    return f"{label}: {exc}"


#: Pauses while a host catches up with a push or a merge it just accepted.
SETTLE_SECONDS = (1.0, 2.0, 3.0, 4.0, 5.0)
_sleep = time.sleep


def _settled(host: ReviewHost, request: ReviewRequest, done) -> ReviewRequest:
    """Re-read ``request`` until ``done(request)`` or the settle budget is spent."""
    for pause in SETTLE_SECONDS:
        if done(request):
            break
        _sleep(pause)
        request = host.read(request.number)
    return request


def _wait(request: ReviewRequest, text: str) -> int:
    _say(text)
    _mw()._print(f"{review.REQUEST_MARKER}{request.provider} {request.number} {request.url}")
    return review.REVIEW_WAITING_EXIT_CODE


def _recorded(ctx: MergeContext, host: ReviewHost):
    ref = _item(ctx)
    receipt = receipts.load(ref, ctx.args.branch, ctx.args.target) if ref else None
    return review.recorded(
        receipt.review_request if receipt else {}, host, ctx.args.branch, ctx.args.target
    )


def _queue_lands_it(ctx: MergeContext, lane: str) -> bool:
    """Whether the merge queue, not a direct merge, lands this lane.

    The queue path owns the review wait and refuses a failed probe by name.
    A lane whose open request is already approved at its head keeps that
    head, so integrating the target again cannot cost the approval.
    """
    from yoke_core.domain.merge_queue_route_selection import project_declares_merge_queue

    declared, probe_error = project_declares_merge_queue(ctx.project or "")
    if declared and not probe_error:
        try:
            request = review.host_for(ctx).find_open(ctx.args.branch, ctx.args.target)
        except ReviewHostError:
            request = None
        ctx.keep_approved_head = bool(
            request is not None and request.head_sha == lane and request.approved_head
            and not request.changes_requested and not request.conflicted
        )
    return bool(declared or probe_error)


def resume_review(ctx: MergeContext) -> Optional[int]:
    """Continue a request already submitted for the current lane head.

    ``None`` means there is nothing to resume, or the host asks for the
    target to be integrated first: the caller integrates and submits anew.
    """
    lane = git.head_of(ctx.repo_root, ctx.args.branch)
    if not lane or _queue_lands_it(ctx, lane):
        return None
    try:
        host = review.host_for(ctx)
        # Only a request this landing recorded resumes: one opened by hand,
        # or one whose record did not stick, goes through integration and
        # the tests before it is submitted (and then reused) again.
        recorded = _recorded(ctx, host)
        if recorded is None or recorded.submitted_sha != lane:
            return None
        request = host.read(recorded.number)
    except ReviewHostError as exc:
        return _refuse(_host_refusal(exc))
    verdict = review.evaluate(request, lane, command=_command(ctx))
    if verdict.action == review.INTEGRATE:
        _mw()._print(f"{verdict.message}", err=True)
        return None
    _mw()._print(f"Resuming review on {request.describe()} for {lane[:12]}.")
    return _advance(ctx, host, request, lane, verdict)


def submit_review(ctx: MergeContext) -> int:
    """Publish the lane, open or reuse its request, record it, and advance."""
    from yoke_core.domain.qa_case_ci_lane import push_lane
    from yoke_core.domain.qa_case_execution import QaCaseExecutionError

    try:
        host = review.host_for(ctx)
    except ReviewHostError as exc:
        return _refuse(_host_refusal(exc))
    _mw()._print(f"Publishing {ctx.args.branch} for review...")
    try:
        submitted = push_lane(
            Path(ctx.worktree_path), ctx.args.branch,
            project=ctx.project or "", target=ctx.args.target,
        )
    except QaCaseExecutionError as exc:
        return _refuse(
            f"review_publish_failed: {exc}. Only the lane branch is pushed for review; "
            f"nothing else changed. Fix the cause, then rerun `{_command(ctx)}`."
        )
    try:
        request = host.find_open(ctx.args.branch, ctx.args.target) or host.open_request(
            ctx.args.branch, ctx.args.target,
            title=f"Merge {ctx.args.branch}",
            body=f"Opened by Yoke for {ctx.public_ref or ctx.args.branch}.",
        )
        # The host can report the request's old head for a moment after a push.
        request = _settled(host, request, lambda seen: seen.head_sha == submitted)
    except ReviewHostError as exc:
        return _refuse(_host_refusal(exc))
    _mw()._print(f"Review request: {request.describe()} ({request.provider})")
    if ref := _item(ctx):
        note = receipts.record_review_request(
            ref, branch=ctx.args.branch, target=ctx.args.target,
            request=review.as_recorded(request, submitted).payload(),
        )
        if note:
            _mw()._print(f"WARNING: {note}", err=True)
    if request.head_sha != submitted:
        return _wait(request, (
            f"review_head_pending: {request.describe()} does not show {submitted[:12]} "
            f"as its head yet; nothing merged. Rerun `{_command(ctx)}` in a minute."
        ))
    verdict = review.evaluate(request, submitted, command=_command(ctx))
    if verdict.action == review.INTEGRATE:
        return _wait(request, verdict.message)
    return _advance(ctx, host, request, submitted, verdict)


def _advance(
    ctx: MergeContext,
    host: ReviewHost,
    request: ReviewRequest,
    submitted: str,
    verdict: review.Verdict,
) -> int:
    command = _command(ctx)
    if verdict.action == review.REFUSE:
        return _refuse(verdict.message)
    if verdict.action == review.WAIT:
        return _wait(request, verdict.message)
    try:
        if verdict.action == review.MERGE:
            _mw()._print(f"Merging {request.describe()} at {submitted[:12]}...")
            answer = host.merge(request.number, submitted, squash=request.squash)
            if answer.status == MERGE_HEAD_MOVED:
                return _refuse(
                    f"review_head_moved: the host refused merging {request.describe()} "
                    f"because its head is no longer the approved commit "
                    f"{submitted[:12]} ({answer.message}); nothing merged. Rerun "
                    f"`{command}` to submit the current lane head."
                )
            if answer.status == MERGE_NOT_ALLOWED:
                return _wait(
                    request, review.maintainer_must_merge(request, command, answer.message).message
                )
            if answer.status != MERGE_DONE:
                return _refuse(
                    f"review_merge_refused: the host refused merging "
                    f"{request.describe()}: {answer.message}. Nothing landed; fix the "
                    f"cause on the host, then rerun `{command}`."
                )
            # The host can still report the request open just after merging it;
            # the fresh-fetch proof below is what the landing rests on.
            merged = _settled(host, host.read(request.number), lambda seen: seen.state == MERGED)
            if answer.merge_sha and (merged.state != MERGED or not merged.merge_sha):
                merged = replace(merged, state=MERGED, merge_sha=answer.merge_sha)
            request = merged
    except ReviewHostError as exc:
        return _refuse(_host_refusal(exc))
    try:
        landed = review.prove(ctx.repo_root, request, submitted, ctx.args.target)
    except LandingUnverified as exc:
        return _refuse(str(exc))
    ctx.review_landed_sha = landed
    _mw()._print(f"Verified: {request.describe()} landed {submitted[:12]} as {landed[:12]}.")
    _mw()._print(f"{review.LANDED_MARKER}{landed}")
    from yoke_core.engines.merge_worktree_cleanup import _post_merge_cleanup

    return _post_merge_cleanup(ctx, no_changes=False, pr_num=request.number)


__all__ = ["resume_review", "submit_review"]
