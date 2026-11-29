"""Read a review landing's answer off the merge engine's output.

The engine exits :data:`~yoke_core.domain.review_landing.REVIEW_WAITING_EXIT_CODE`
when the landing waits on review, naming the request on a
:data:`~yoke_core.domain.review_landing.REQUEST_MARKER` line; a landed review
names the commit the host landed on a
:data:`~yoke_core.domain.review_landing.LANDED_MARKER` line, which close-out
proves on the published target in place of lane ancestry.
"""

from __future__ import annotations

from typing import Sequence

from yoke_core.domain import review_landing as review
from yoke_core.domain.direct_delivery import delivery_refusal, engine_line
from yoke_core.domain.standalone_item_merge_outcome import StandaloneMergeOutcome


def landed_sha(output: str) -> str:
    """The commit a review landing put on the target; empty for other routes."""
    return engine_line(output, review.LANDED_MARKER).removeprefix(review.LANDED_MARKER).strip()


def waiting_outcome(
    *,
    output: str,
    commit_sha: str,
    touched: tuple[str, ...],
    warnings: Sequence[str],
) -> StandaloneMergeOutcome:
    """The landing-pending answer: the item waits in review, claims held."""
    marker = engine_line(output, review.REQUEST_MARKER).removeprefix(review.REQUEST_MARKER)
    _provider, _, rest = marker.partition(" ")
    number = rest.partition(" ")[0]
    waiting = delivery_refusal(output) or "review_waiting: the request waits on review"
    return StandaloneMergeOutcome(
        ok=True,
        exit_code=0,
        already_merged=False,
        commit_sha=commit_sha,
        touched_files=touched,
        landing_pending=True,
        pr_num=number,
        output=output,
        warnings=(*warnings, waiting.split("\n" + review.REQUEST_MARKER, 1)[0]),
    )


__all__ = ["landed_sha", "waiting_outcome"]
