"""Hold a merge-queue entry until review approved the commit it carries.

GitHub's queue merges whatever enters it once its checks pass, so entering
is the landing decision. A pull request whose branch requires review, or
whose project sets ``always_send_to_review``, enters only once an approval
covers its head commit and nobody is requesting changes. Until then the
landing waits with the item in review, nothing armed and nothing queued.
"""

from __future__ import annotations

from yoke_contracts.review_request import ReviewHostError

from yoke_core.domain.merge_context import MergeContext
from yoke_core.domain.merge_delivery_route import always_send_to_review


def review_wait(ctx: MergeContext, pr_num: str, lane_head: str) -> tuple[str, str]:
    """``(waiting, refusal)``: why entry waits on review, or why it cannot be read."""
    from yoke_core.domain.review_landing_app_api import app_review_host

    try:
        request = app_review_host(ctx).read(pr_num)
    except ReviewHostError as exc:
        return "", (
            f"{exc.reason}: whether pull request {pr_num} is approved could not be "
            f"read, so it was not queued: {exc}"
        )
    always = always_send_to_review(ctx.repo_root or "")
    # A branch rule counts even when GitHub already says APPROVED: an approval
    # it keeps across a push is not an approval of the commit being queued.
    if not (always or request.review_rule or request.review_required
            or request.changes_requested):
        return "", ""
    where = request.describe()
    if request.changes_requested:
        return (
            f"review_changes_requested: {', '.join(request.changes_requested)} "
            f"requested changes on {where}; it was not queued. Make them in the "
            "lane, commit, and rerun the merge."
        ), ""
    if request.head_sha != lane_head or not request.approved_head or request.review_required:
        return (
            f"review_waiting: {where} enters the merge queue only once an approval "
            f"covers {lane_head[:12]}; nothing was queued. The item stays in review "
            "with its lane and claims held; rerun the merge once it is approved."
        ), ""
    return "", ""


__all__ = ["review_wait"]
