"""The reserved ``qa-walk:`` launch key grammar every partition recipe emits.

An item or member walk is ``qa-walk:REF:LEG:KEY:ATTEMPT``; a standalone plan
uses ``PLAN@SHA`` as REF and ``-`` as LEG. A run-scoped plan or plan group is
``qa-walk:RUN:STAGE:PLAN:-:KEY:ATTEMPT``. KEY is always the 64-hex partition
key and ATTEMPT a positive integer.
"""

from __future__ import annotations

import re

from yoke_contracts.refusal_recovery import compose_refusal

WALK_KEY_PREFIX = "qa-walk:"
_KEY = r"([0-9a-f]{64}):([1-9][0-9]*)"
ITEM_WALK_KEY = re.compile(rf"qa-walk:([^:]+):([^:]+):{_KEY}")
RUN_PLAN_WALK_KEY = re.compile(rf"qa-walk:[^:]+:[^:]+:[^:]+:-:{_KEY}")

MALFORMED_WALK_KEY_RECOVERY = (
    "Copy the launch command the free walk partition prints. Its key is "
    "qa-walk:SUBJECT:SCOPE:KEY:ATTEMPT, with the item or member ref and its "
    "transition or stage, or RUN:STAGE:PLAN and - for a run-scoped plan or plan "
    "group; KEY is the 64-hex partition key from `yoke qa plan partitions "
    "<subject flags>` and ATTEMPT a positive integer. Follow "
    "https://upyoke.com/docs/verification/walking#launch-a-walker"
)


def malformed_walk_key_refusal(key: str) -> str | None:
    """Name why a reserved walk key can never grant delegated QA access."""
    if not key.startswith(WALK_KEY_PREFIX):
        return None
    if ITEM_WALK_KEY.fullmatch(key) or RUN_PLAN_WALK_KEY.fullmatch(key):
        return None
    return compose_refusal(
        f"idempotency key {key!r} uses the reserved qa-walk: prefix but is not a "
        "QA walk launch key, so the launched walker would get no delegated QA access",
        recovery=MALFORMED_WALK_KEY_RECOVERY,
    )


__all__ = [
    "ITEM_WALK_KEY",
    "RUN_PLAN_WALK_KEY",
    "WALK_KEY_PREFIX",
    "malformed_walk_key_refusal",
]
