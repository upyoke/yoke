"""Shared item-transition guidance for the public and runtime plan help."""

DELEGATED_ITEM_TRANSITION_HELP = (
    "For a claimless delegated item-transition walk, stay in the neutral launch directory, "
    "omit --checkout-path and pass the exact --partition KEY, --expected-branch BRANCH "
    "and --expected-sha FULL_SHA so the server resolves the requester's recorded lane. "
    "When the partition read reports no checkout lane, the item is laneless: omit "
    "--expected-branch, and pass --expected-sha only with the evidence commit that read "
    "reports. An item with a lane, including a retired one, still requires both pins."
)
