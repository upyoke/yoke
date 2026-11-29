"""Decide what a landing under review does next, and prove it landed.

A review landing has one submitted commit: the lane head Yoke pushed and
recorded on the item's merge receipt. Every decision is about that commit.
The request merges only when an approval covers that commit itself, the
required checks on it passed, and the host lets this sign-in merge; the
merge names the commit so the host refuses it if the head moved. Anything
short of that waits, with the item in review and its lane and claims held,
or refuses with what to do.

Close-out never trusts a push or a merge reply. The host must report the
request merged, from the submitted commit, into the target; the commit the
host reports landing (a merge, squash or rebase commit) must then be on the
target after a fresh fetch.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from yoke_contracts.review_request import (
    CHECKS_FAILED,
    CHECKS_PENDING,
    CLOSED,
    MERGED,
    PROVIDER_APP,
    PROVIDERS,
    RecordedRequest,
    ReviewHost,
    ReviewHostError,
    ReviewRequest,
)
from yoke_contracts.runtime_ports.credentialed_git import get_credentialed_git

from yoke_core.domain.gh_rest_transport_fakes import FAKE_DIR_ENV
from yoke_core.domain.merge_context import MergeContext
from yoke_core.domain.merge_landing_proof import LandingUnverified, verified_target_sha

#: Exit code the merge engine returns when the landing waits on review.
REVIEW_WAITING_EXIT_CODE = 9
#: The engine's stdout lines naming the request and the landed commit.
REQUEST_MARKER = "YOKE_REVIEW_REQUEST="
LANDED_MARKER = "YOKE_REVIEW_LANDED="

MERGE = "merge"
WAIT = "wait"
REFUSE = "refuse"
LANDED = "landed"
INTEGRATE = "integrate"


@dataclass(frozen=True)
class Verdict:
    action: str
    message: str = ""


def sign_in_kind(repo_root: str) -> tuple[str, str]:
    """``(kind, note)``: the review sign-in ``origin`` selects.

    Under the REST fake seam (:mod:`yoke_core.domain.gh_rest_transport_fakes`)
    the only GitHub there is answers through the App, so the App is chosen.
    """
    if os.environ.get(FAKE_DIR_ENV, "").strip():
        return PROVIDER_APP, ""
    selected = get_credentialed_git().review_sign_in(repo_root)
    return str(selected.get("kind") or ""), str(selected.get("note") or "")


def host_for(ctx: MergeContext) -> ReviewHost:
    """The review host on the sign-in ``origin`` selects; refuses ``own``."""
    kind, note = sign_in_kind(str(ctx.repo_root))
    if kind == PROVIDER_APP:
        from yoke_core.domain.review_landing_app_api import app_review_host

        return app_review_host(ctx)
    if kind in PROVIDERS:
        return get_credentialed_git().review_host(str(ctx.repo_root), kind)
    why = note or "no Yoke App, gh or glab sign-in reaches it"
    raise ReviewHostError(
        "review_route_unavailable",
        f"landing on {ctx.args.target} goes to review, but nothing here can open a "
        f"request ({why}). Nothing changed. Install `gh` (GitHub) or `glab` (GitLab) "
        "and sign in, or merge it on the host yourself.",
    )


def recorded(receipt_request: dict, host: ReviewHost, branch: str, target: str):
    """The receipt's request when it belongs to this host and identity."""
    request = RecordedRequest.from_payload(receipt_request)
    if request is None or request.provider != host.provider:
        return None
    if (request.source, request.target) != (branch, target):
        return None
    return request


def as_recorded(request: ReviewRequest, submitted: str) -> RecordedRequest:
    return RecordedRequest(
        provider=request.provider, number=request.number, url=request.url,
        source=request.source, target=request.target, submitted_sha=submitted,
    )


def evaluate(request: ReviewRequest, submitted: str, *, command: str) -> Verdict:
    """The next step for ``request`` whose submitted commit is ``submitted``."""
    where, short = request.describe(), submitted[:12]
    rerun = f"rerun `{command}`"
    if request.state == MERGED:
        return Verdict(LANDED)
    if request.state == CLOSED:
        return Verdict(REFUSE, (
            f"review_request_closed: {where} was closed without merging; nothing "
            f"landed. Reopen it on the host and {rerun}, or merge it there yourself."
        ))
    if request.head_sha != submitted:
        return Verdict(REFUSE, (
            f"review_head_moved: {where} now carries {request.head_sha[:12]}, not the "
            f"submitted commit {short}; nothing merged. Bring that commit into the "
            f"lane (or push the lane over it) and {rerun}."
        ))
    if request.conflicted or request.behind:
        state = "conflicts with" if request.conflicted else "is behind"
        return Verdict(INTEGRATE, (
            f"review_target_moved: {where} {state} {request.target}; nothing "
            f"merged. {rerun.capitalize()} to bring {request.target} into the lane "
            "and submit the new commit."
        ))
    if request.changes_requested:
        who = ", ".join(request.changes_requested)
        return Verdict(WAIT, (
            f"review_changes_requested: {who} requested changes on {where}. Make "
            f"them in the lane, commit, and {rerun} to submit the new commit."
        ))
    if request.draft:
        return Verdict(WAIT, f"review_waiting: {where} is a draft; mark it ready, then {rerun}.")
    if request.checks == CHECKS_FAILED:
        return Verdict(REFUSE, (
            f"review_checks_failed: required checks failed on {short} in {where}: "
            f"{', '.join(request.failed_checks) or 'unnamed'}. Fix them in the lane, "
            f"commit, and {rerun}."
        ))
    if not request.approved_head or request.review_required:
        return Verdict(WAIT, (
            f"review_waiting: {where} waits for an approval of {short}, the "
            f"submitted commit. The item stays in review with its lane and claims "
            f"held; {rerun} once it is approved."
        ))
    if request.checks == CHECKS_PENDING:
        return Verdict(WAIT, (
            f"review_waiting: required checks on {short} are still running in "
            f"{where}; {rerun} once they finish."
        ))
    if request.can_merge is False:
        return maintainer_must_merge(request, command, "")
    if request.blocker:
        return Verdict(WAIT, (
            f"review_waiting: {where} is approved but the host still holds it "
            f"({request.blocker}); clear that on the host, then {rerun}."
        ))
    return Verdict(MERGE)


def maintainer_must_merge(request: ReviewRequest, command: str, said: str) -> Verdict:
    host = f" The host said: {said}." if said else ""
    return Verdict(WAIT, (
        f"review_maintainer_must_merge: {request.describe()} is approved with its "
        f"checks green, but this sign-in may not merge into {request.target}.{host} "
        f"A maintainer must merge it; then rerun `{command}` to close out."
    ))


def prove(repo_root: str, request: ReviewRequest, submitted: str, target: str) -> str:
    """The landed commit, once the host and a fresh fetch both say so."""
    where = request.describe()
    keep = "Nothing closed; the lane and its claims are kept."
    if request.state != MERGED or not request.merge_sha:
        raise LandingUnverified(
            f"review_landing_unproven: {where} is {request.state}, not merged with a "
            f"landed commit. {keep} Rerun the merge once the host reports it merged."
        )
    if request.head_sha != submitted or request.target != target:
        raise LandingUnverified(
            f"review_landing_identity_mismatch: {where} merged {request.head_sha[:12]} "
            f"into {request.target}, not the submitted commit {submitted[:12]} into "
            f"{target}. {keep} Land the submitted commit, then rerun the merge."
        )
    verified_target_sha(repo_root, target, request.merge_sha)
    return request.merge_sha


__all__ = [
    "INTEGRATE", "LANDED", "LANDED_MARKER", "MERGE", "REFUSE", "REQUEST_MARKER",
    "REVIEW_WAITING_EXIT_CODE", "Verdict", "WAIT", "as_recorded", "evaluate",
    "host_for", "maintainer_must_merge", "prove", "recorded", "sign_in_kind",
]
