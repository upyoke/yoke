"""What a takeover keeps counting, in the words holders read.

A takeover moves each member's QA requirements to the successor run with
the same IDs, and the gate counts the latest pass on each moved requirement
whichever run recorded it (qa_requirement_pass_currency). These sentences
tell holders that rule and its real exceptions, so no holder reruns a check
that already passed.
"""

from __future__ import annotations


def carried_passes_count(run_id: str) -> str:
    """The rule itself: a moved requirement keeps the passes it already has."""
    return (
        f"Passes already recorded on requirements a takeover moved to run "
        f"{run_id} still count there, whichever run recorded them."
    )


CARRY_EXCEPTIONS = (
    "A pass does not carry when it was recorded against a different "
    "destination or before its case's method_config was corrected; "
    "requirements kept on the old run and closed plan groups do not move."
)

FOREIGN_EVIDENCE_RULE = (
    "Evidence from a standalone plan, another member's requirement or "
    "another stage does not count unless steering waives the requirement "
    "with it."
)


def carried_pass_rule(run_id: str) -> str:
    """The whole rule: what carries, its exceptions, and what never counts."""
    return f"{carried_passes_count(run_id)} {CARRY_EXCEPTIONS} {FOREIGN_EVIDENCE_RULE}"


__all__ = [
    "CARRY_EXCEPTIONS",
    "FOREIGN_EVIDENCE_RULE",
    "carried_pass_rule",
    "carried_passes_count",
]
