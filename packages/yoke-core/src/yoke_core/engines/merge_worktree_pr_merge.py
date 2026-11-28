"""Pinned REST PR merge with the merge-state-aware retry guard.

Every merge request names the candidate commit (``ctx.candidate_head_sha``)
CI verified, through GitHub's ``sha`` field, so GitHub refuses the merge if
the pull request head moved. A retry sends the same pin.
"""

from __future__ import annotations

from yoke_contracts.github_app_installation_permissions import (
    GITHUB_CONTENTS_WRITE_PERMISSION_LEVELS as CONTENTS_WRITE,
)

from yoke_core.domain import gh_rest_transport
from yoke_core.domain.gh_rest_transport import (
    RestRequest,
    RestTransportError,
    RestUnprocessableError,
    request_with_retry,
)
from yoke_core.domain.merge_github_rest import (
    AuthResolutionFailed,
    PrMergeResult,
    get_pr_merge_state,
    resolve_auth,
)
from yoke_core.domain.merge_context import MergeContext
from yoke_core.domain.project_github_auth import GITHUB_AUTHORITY_USER

# GitHub answers 409 when the ``sha`` sent with a merge is not the PR head.
_HEAD_MOVED_STATUS = 409


def merge_pr(ctx: MergeContext, pr_num: str, head_sha: str) -> PrMergeResult:
    """Merge the PR via ``PUT /pulls/{n}/merge`` pinned to ``head_sha``.

    Refuses without a request when ``head_sha`` is empty. ``success=True``
    for a merged PR, ``success=False`` with ``error_detail`` otherwise.
    """
    if not head_sha:
        return PrMergeResult(success=False, error_detail=(
            f"merge refused: no verified candidate commit for PR #{pr_num}; "
            "nothing was merged. Re-run `yoke merge item` to verify the head again."
        ))
    # Landing is the approval-bearing act, and a repository ruleset may count
    # the App differently from the operator for the approvals it requires.
    try:
        auth = resolve_auth(
            ctx, required_permissions=CONTENTS_WRITE,
            required_authority=GITHUB_AUTHORITY_USER,
        )
    except AuthResolutionFailed as exc:
        return PrMergeResult(
            success=False, error_detail=f"auth resolution failed: {exc}"
        )
    owner, repo = gh_rest_transport.split_repo(auth.repo)
    req = RestRequest(
        method="PUT",
        path=f"/repos/{owner}/{repo}/pulls/{pr_num}/merge",
        body={"merge_method": "merge", "sha": head_sha},
    )
    try:
        resp = request_with_retry(req, token=auth.token)
    except RestUnprocessableError as exc:
        body_text = (exc.body or "") + " " + str(exc)
        signature = (
            "graphql-base-branch-modified"
            if "base branch was modified" in body_text.lower()
            else None
        )
        return PrMergeResult(
            success=False,
            error_detail=f"merge rejected (HTTP {exc.status}): {exc}",
            retryable_signature=signature,
        )
    except RestTransportError as exc:
        if exc.status == _HEAD_MOVED_STATUS:
            return PrMergeResult(success=False, error_detail=(
                f"merge refused: PR #{pr_num} head is no longer the verified "
                f"candidate {head_sha[:12]}; nothing was merged ({exc}). "
                "Re-run `yoke merge item` to verify the new head."
            ))
        return PrMergeResult(
            success=False, error_detail=f"merge failed: {exc}"
        )
    payload = resp.body if isinstance(resp.body, dict) else {}
    if bool(payload.get("merged")):
        return PrMergeResult(success=True)
    return PrMergeResult(
        success=False,
        error_detail=(
            f"merge call returned 2xx but merged=False "
            f"(message={payload.get('message')!r})"
        ),
    )


def run_pr_merge_with_retry_guard(
    pr_num: str,
    pr_url: str,
    ctx: MergeContext,
    emit_merge_event,
) -> PrMergeResult:
    """Merge ``pr_num`` pinned to ``ctx.candidate_head_sha``, with one retry.

    The transport already retries on canonical transient signatures. When
    the first attempt fails with a ``Base branch was modified`` envelope,
    re-check merge-state and retry with the same pin only if it is clean /
    mergeable. Emits ``MergePullRequestMergeRetried`` on retry.
    """
    head_sha = ctx.candidate_head_sha or ""
    first = merge_pr(ctx, pr_num, head_sha)
    if first.success:
        return first
    if first.retryable_signature != "graphql-base-branch-modified":
        return first

    state, state_err = get_pr_merge_state(ctx, pr_num)
    if state_err is not None or state is None:
        return PrMergeResult(
            success=False,
            error_detail=(
                (first.error_detail or "")
                + (
                    f"; merge-state recheck failed: {state_err}"
                    if state_err else ""
                )
            ),
        )
    if (
        state.merge_state_status.lower() != "clean"
        or state.mergeable.lower() != "true"
    ):
        return PrMergeResult(
            success=False,
            error_detail=(
                (first.error_detail or "")
                + f"; refusing retry, mergeable_state={state.merge_state_status!r} "
                f"mergeable={state.mergeable!r}"
            ),
        )

    emit_merge_event(
        "MergePullRequestMergeRetried",
        outcome="retry",
        item_id=ctx.item_id,
        context={
            "branch": ctx.args.branch,
            "target": ctx.args.target,
            "pr_num": pr_num,
            "pr_url": pr_url,
            "attempt_index": 1,
            "stderr_signature": first.retryable_signature,
            "merge_state_status": state.merge_state_status,
            "mergeable": state.mergeable,
            "head_sha": head_sha,
        },
    )
    return merge_pr(ctx, pr_num, head_sha)
