"""Shared explanation of deployment-run member removal."""

REMOVAL_EFFECT = (
    "A takeover can enroll the item again after an item-QA removal or a new landing. "
    "A removal before the run starts stays in effect across takeovers until the item "
    "lands again or you add it back."
)

#: Recovery for a red or blocked member: it stays, and the takeover carries it.
RED_MEMBER_RECOVERY = (
    "Leave a red member in its run: merge its rework, then cut the next release "
    "from a commit that contains it; that release takes the run over and carries "
    "the member and its QA. `remove-item` is only for a member leaving scope."
)
