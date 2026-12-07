"""Holders read that recorded passes still count after a release takeover."""

from __future__ import annotations

import pytest

from yoke_core.domain.deployment_qa_pass_carry_text import (
    CARRY_EXCEPTIONS,
    FOREIGN_EVIDENCE_RULE,
    carried_pass_rule,
    carried_passes_count,
)
from yoke_core.domain.deployment_qa_stage_wake import stage_wait_message
from yoke_core.domain.deployment_qa_takeover_notice import moved_member_body
from yoke_core.domain.merge_queue_landing_notice import HOLDER

OLD = "run-old"
NEW = "run-new"


def _notice(*, manual_only: bool, fully_passed: bool = False, route: str = HOLDER) -> str:
    return moved_member_body(
        route,
        item_ref="YOK-1",
        old_id=OLD,
        new_id=NEW,
        stage_name="item-qa",
        manual_only=manual_only,
        fully_passed=fully_passed,
    )


def test_rule_names_the_carry_its_exceptions_and_foreign_evidence() -> None:
    rule = carried_pass_rule(NEW)
    assert rule.startswith(
        f"Passes already recorded on requirements a takeover moved to run {NEW} "
        "still count there, whichever run recorded them."
    )
    for exception in (
        "a different destination",
        "method_config was corrected",
        "requirements kept on the old run",
        "closed plan groups",
    ):
        assert exception in CARRY_EXCEPTIONS
    for foreign in ("standalone plan", "another member's requirement", "another stage"):
        assert foreign in FOREIGN_EVIDENCE_RULE
    assert "unless steering waives the requirement with it" in FOREIGN_EVIDENCE_RULE


def test_partly_passed_notice_says_passes_carry_and_what_is_owed() -> None:
    body = _notice(manual_only=False)
    assert carried_passes_count(NEW) in body
    assert "Only its moved cases without a pass are still owed" in body
    assert f"they open when {NEW} reaches item QA stage 'item-qa'" in body
    assert CARRY_EXCEPTIONS in body
    assert FOREIGN_EVIDENCE_RULE in body


@pytest.mark.parametrize("route", [HOLDER, "steering"])
def test_manual_only_notice_says_passes_carry_and_what_is_owed(route: str) -> None:
    body = _notice(manual_only=True, route=route)
    assert carried_passes_count(NEW) in body
    assert "Only its manual-wake evidence without a pass is still owed." in body
    assert CARRY_EXCEPTIONS in body
    assert FOREIGN_EVIDENCE_RULE in body


def test_fully_passed_notice_is_unchanged() -> None:
    assert _notice(manual_only=False, fully_passed=True) == (
        f"YOK-1's QA moved from run {OLD} to run {NEW}. "
        "Recorded passes carry; nothing to re-run."
    )


def test_item_qa_wake_states_the_rule_without_voiding_earlier_passes() -> None:
    body = stage_wait_message(
        run_id=NEW,
        stage_name="item-qa",
        item_ref="YOK-1",
        target_tier="production",
        revision="abc123",
        reasons="case 7 has no verdict",
        route=HOLDER,
        names_cases=False,
    )
    assert "never counts evidence from another stage" not in body
    assert "The stage credits this member's own requirements at this stage." in body
    assert carried_pass_rule(NEW) in body
