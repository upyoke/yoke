"""Boundary selection between the merge queue and the standalone engine.

One capability probe decides where a standalone item branch lands. The
probe rides the project-scoped capability read so it relays over an https
control plane exactly as it dispatches in-process locally — the merge
boundary runs on the machine that holds the git repository, never with
its own database connection. Callers get one result shape either way:
the queue outcome is adapted into :class:`StandaloneMergeOutcome`, so
the dispatch sites that already consume the standalone engine swap a
function name and keep their handling unchanged.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Any, Callable, Optional

from yoke_contracts.api.function_call import TargetRef

from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain.capability_undeclare_remedy import undeclare_remedy
from yoke_core.domain.integration_dependency_refusal import (
    integration_dependency_refusal,
)
from yoke_core.domain.merge_architecture_edge_admission import (
    GATE as EDGE_GATE,
    architecture_edge_refusal,
)
from yoke_core.domain.merge_candidate_review_admission import (
    candidate_review_refusal,
)
from yoke_core.domain.merge_queue_route import land_item_through_merge_queue
from yoke_core.domain.merge_delivery_route import resolve as resolve_delivery
from yoke_core.domain.projects_seed_ci_workflow import (
    MERGE_QUEUE_CAPABILITY_TYPE,
)
from yoke_core.domain.standalone_item_merge import (
    StandaloneMergeOutcome,
    merge_standalone_branch,
)
from yoke_core.domain.merge_worktree_lookup import _find_worktree
from yoke_core.domain.merge_context import (
    MergeArgs,
    MergeContext,
)

call_dispatcher = get_structured_dispatch().call_dispatcher

CAPABILITY_HAS_FUNCTION_ID = "projects.capability.has"


def project_declares_merge_queue(
    project: str,
    *,
    dispatch: Callable[..., Any] = call_dispatcher,
) -> tuple[bool, Optional[str]]:
    """Read whether ``project`` declares the merge-queue capability.

    The read is ``projects.capability.has``, gated by project read access,
    so any actor who may land the project's items may ask it; it needs no
    org-global raw-read grant.

    Returns ``(declared, error)``; a probe error, permission refusals
    included, is returned rather than swallowed so a declared-queue project
    cannot silently fall back to a local merge on an outage.
    """
    slug = str(project or "").strip()
    if not slug:
        return False, None
    response = dispatch(
        function_id=CAPABILITY_HAS_FUNCTION_ID,
        target=TargetRef(kind="global"),
        payload={"project": slug, "cap_type": MERGE_QUEUE_CAPABILITY_TYPE},
    )
    if not getattr(response, "success", False):
        error = getattr(response, "error", None)
        return False, (getattr(error, "message", None) or "capability probe failed")
    result = getattr(response, "result", None)
    if not isinstance(result, dict) or not isinstance(result.get("has"), bool):
        return False, "capability probe returned no 'has' answer"
    return result["has"], None


def queue_lane_head(
    *,
    item_id: int,
    branch: str,
    target: str,
    repo_root: str,
    project: str,
    commit_sha: str,
) -> tuple[str, str]:
    """The commit a queue landing is answerable for; the reason it has none.

    The local engine derives this for itself and refuses without it. The queue
    route needs the same answer *before* it reaches a pull request, because
    the lane head is what declines convergence on a pull request that merged
    an older head, and what the landing's receipt names as the commit that
    landed. Handing the queue an empty one disables that guard and records a
    receipt naming no commit at all.

    Strongest answer first: a head the control plane recorded, then the branch
    tip the local engine falls back to, then the receipt — the only surviving
    record of what that lane carried after terminal close-out removes it, and
    what lets a re-entered landing converge.
    """
    if commit_sha:
        return commit_sha, ""
    head = git.head_of(repo_root, branch)
    if head:
        return head, ""
    recorded = receipts.load(item_id, branch, target)
    if recorded is not None and recorded.commit_sha:
        return recorded.commit_sha, ""
    return "", (
        f"queue landing for branch '{branch}' has no lane head: the control "
        f"plane recorded none, '{branch}' does not resolve in {repo_root}, "
        f"and no merge receipt records it landing on '{target}'"
    )


@dataclass(frozen=True)
class RouteAdmission:
    """Whether a lane may take a landing route, and which one.

    ``gate`` names the first refusing gate; ``review_head`` is the commit the
    review answered; ``declares_queue`` selects the queue route.
    """

    gate: str = ""
    refusal: str = ""
    review_head: str = ""
    declares_queue: bool = False


def route_admission(
    *,
    item_id: int,
    branch: str,
    target: str,
    repo_root: str,
    project: str,
    commit_sha: str = "",
    public_ref: str = "",
    resume_command: str = "",
    dispatch: Callable[..., Any] = call_dispatcher,
) -> RouteAdmission:
    """Ask the gates every landing route shares. Reads only.

    The landing asks this before choosing a route; ``yoke merge item --check``
    asks the same function, so the two answers cannot drift.
    """
    dependency_refusal = integration_dependency_refusal(
        item_id=item_id,
        public_ref=public_ref,
        resume_command=resume_command,
        dispatch=dispatch,
    )
    if dependency_refusal:
        return RouteAdmission("integration dependency", dependency_refusal)
    # The head a review would be about, resolved before the route is chosen
    # because the clearance is bound to it. The receipt fallback the queue
    # route uses is deliberately not consulted: a receipt answers for a
    # branch that already landed, and there is nothing left to review there.
    review_head = str(commit_sha or "").strip() or git.head_of(repo_root, branch)
    if review_head:
        review_refusal = candidate_review_refusal(
            item_id=item_id,
            public_ref=public_ref or branch,
            commit_sha=review_head,
            branch=branch,
            target=target,
            repo_root=repo_root,
            dispatch=dispatch,
        )
        if review_refusal:
            return RouteAdmission("candidate review", review_refusal, review_head)
        edge_refusal = architecture_edge_refusal(
            item_id=item_id,
            public_ref=public_ref or branch,
            commit_sha=review_head,
            target=target,
            repo_root=repo_root,
            project=project,
            dispatch=dispatch,
        )
        if edge_refusal:
            return RouteAdmission(EDGE_GATE, edge_refusal, review_head)
    declared, probe_error = project_declares_merge_queue(project, dispatch=dispatch)
    if probe_error:
        return RouteAdmission(
            "merge queue",
            f"merge-queue capability probe failed: {probe_error}. "
            + undeclare_remedy(
                MERGE_QUEUE_CAPABILITY_TYPE,
                project=project,
                consequence="this branch then lands through the "
                "standalone merge engine",
            ),
            review_head,
        )
    return RouteAdmission(review_head=review_head, declares_queue=declared)


def route_standalone_landing(
    *,
    item_id: int,
    branch: str,
    target: str,
    repo_root: str,
    project: str,
    commit_sha: str = "",
    public_ref: str = "",
    local_merge: bool = True,
    resume_command: str = "",
    dispatch: Callable[..., Any] = call_dispatcher,
    wait_for_landing: bool = True,
    relay_launched: bool = False,
) -> StandaloneMergeOutcome:
    """Select the merge boundary for one standalone item branch.

    A project declaring the merge-queue capability lands through the
    queue; every other project asks :mod:`.merge_delivery_route` whether to
    push directly or open a review. A
    failing capability probe refuses rather than silently choosing the
    local engine for a project that may have declared the queue.

    ``resume_command`` is what the caller ran, quoted back verbatim when a
    queue landing runs out of its record wait budget.

    :func:`route_admission` runs first. A candidate a person must review is
    refused there, before either route, because arming, enqueuing and
    merging locally are all landings; the integration dependency gate is
    asked there because queue admission only sees queue members.
    """
    admission = route_admission(
        item_id=item_id,
        branch=branch,
        target=target,
        repo_root=repo_root,
        project=project,
        commit_sha=commit_sha,
        public_ref=public_ref,
        resume_command=resume_command,
        dispatch=dispatch,
    )
    review_head = admission.review_head
    if admission.refusal:
        return StandaloneMergeOutcome(
            ok=False,
            exit_code=1,
            already_merged=False,
            # A dependency refusal answers before any head is resolved.
            commit_sha=review_head or str(commit_sha or ""),
            error=admission.refusal,
        )
    declared = admission.declares_queue
    if not declared:
        route = resolve_delivery(
            repo_root, target, per_item_review=not local_merge,
            resume_command=resume_command or f"yoke merge item {public_ref or branch}",
        )
        if route.refusal:
            return StandaloneMergeOutcome(
                ok=False, exit_code=1, already_merged=False,
                commit_sha=review_head or str(commit_sha or ""), error=route.refusal,
            )
        print(f"Delivery route: {route.reason}", file=sys.stderr, flush=True)
        local_merge = not route.review
        return merge_standalone_branch(
            item_id=item_id,
            branch=branch,
            # The head the review answered, so the gate and the merge cannot
            # name different commits: the local engine would otherwise
            # re-derive the branch tip and land whatever it found there.
            commit_sha=review_head or commit_sha,
            target=target,
            repo_root=repo_root,
            project=project,
            local_merge=local_merge,
            resume_command=resume_command,
        )
    lane_head, head_error = queue_lane_head(
        item_id=item_id,
        branch=branch,
        target=target,
        repo_root=repo_root,
        project=project,
        commit_sha=commit_sha,
    )
    if head_error:
        return StandaloneMergeOutcome(
            ok=False,
            exit_code=1,
            already_merged=False,
            error=head_error,
        )
    outcome = land_item_through_merge_queue(
        # The repository root rides along because the landing has a lane to
        # retire on this machine once the queue merges it on GitHub.
        MergeContext(
            args=MergeArgs(branch=branch, target=target),
            repo_root=repo_root,
            worktree_path=_find_worktree(branch, repo_root),
            project=project,
        ),
        public_ref=public_ref or branch,
        commit_sha=lane_head,
        target=target,
        resume_command=resume_command,
        dispatch=dispatch,
        wait_for_landing=wait_for_landing,
        relay_launched=relay_launched,
    )
    return StandaloneMergeOutcome(
        ok=outcome.ok,
        exit_code=outcome.exit_code,
        already_merged=outcome.already_merged,
        # The lane head is what the item's own verification covered and what
        # its evidence record is answerable for; the queue's merge commit
        # belongs to the base branch, exactly as in the local engine's result.
        commit_sha=outcome.commit_sha,
        merge_sha=outcome.merge_sha,
        # Resolved from the landed pull request rather than from a local
        # diff, but it is the same fact the local engine reports and the
        # same fact the item's evidence record is refused without.
        touched_files=outcome.touched_files,
        pushed=outcome.ok and not outcome.landing_pending,
        landing_pending=outcome.landing_pending,
        pr_num=outcome.pr_num,
        enqueued_at=outcome.enqueued_at,
        error=outcome.error,
        warnings=outcome.warnings,
    )


__all__ = [
    "RouteAdmission",
    "project_declares_merge_queue",
    "queue_lane_head",
    "route_admission",
    "route_standalone_landing",
]
