"""Wake whoever a deployment run's waiting QA stage is owed to.

An item-scoped stage wakes that member's claim holder (or the project's
steering seat, when the claim holder is gone); a run-scoped stage has no
single member to address, so it wakes the run's live driver (or the
project's steering seat when none is attached) instead. The item-scoped branch reuses
:mod:`yoke_core.domain.merge_queue_landing_notice`'s recipient/delivery
primitives; the run-scoped branch reuses
:mod:`yoke_core.domain.deployment_run_driver_notice`, which owns the
driver-or-steering recipient rule and the delivery contract every
run-scoped wait shares. A wait nobody is addressable for still shows in
the stage's own diagnostic.
"""

from __future__ import annotations

from yoke_contracts.timestamps import parse_instant, utc_now

from datetime import datetime
from typing import Any, Optional

from yoke_core.domain.deployment_qa_pass_carry_text import carried_pass_rule
from yoke_core.domain.deployment_run_driver_notice import (
    DRIVER,
    push_run_scoped_notice,
)
from yoke_core.domain.merge_queue_landing_notice import HOLDER, push_notice
from yoke_core.domain.qa_host_health import HOST_WAIT_TEACHING
from yoke_core.domain.qa_partition_launch_recipe import partition_launch_command
from yoke_core.domain.qa_walk_launch_required import WALK_LAUNCH_GUIDANCE

#: Identity every item-scoped and run-scoped QA wait notice shares, so a
#: later reader can find every still-pending wait without parsing bodies.
DEPLOYMENT_QA_STAGE_WAIT_PREFIX = "deployment-qa-stage-wait:"

#: The member slot a run-scoped wait stores instead of an item id.
RUN_SCOPED_WAIT_TOKEN = "run"


def stage_wait_idempotency_key(
    run_id: str, stage_name: str, item_id: int, target_digest: str = ""
) -> str:
    """One uncancelled notice per run/stage/item/attempt.

    ``target_digest`` is the stage's own pinned-target identity
    (:func:`deployment_qa_stage_gate.deployment_qa_stage_status`'s
    ``target_digest``): stable across every recheck of the SAME wait, and
    different when the pinned target changes within the stage's existing
    retry/requirement contract. Folding it in means a genuinely distinct
    attempt gets its own notice instead of being silently absorbed by an
    earlier wait's key -- it does not authorize swapping a frozen run's
    candidate; that stays a replacement run's job.
    """
    return (
        f"{DEPLOYMENT_QA_STAGE_WAIT_PREFIX}{run_id}:{stage_name}:"
        f"{item_id}:{target_digest}"
    )


def run_stage_wait_idempotency_key(
    run_id: str, stage_name: str, target_digest: str = ""
) -> str:
    """One uncancelled notice per run/stage/attempt, mirroring the item key."""
    return (
        f"{DEPLOYMENT_QA_STAGE_WAIT_PREFIX}{run_id}:{stage_name}:"
        f"{RUN_SCOPED_WAIT_TOKEN}:{target_digest}"
    )


def _execution_context(*, target_tier: str, revision: str) -> str:
    """Name the configured target and revision a wait's evidence is against.

    Rendered once into the notice body rather than left to a live status
    lookup, because these two facts are frozen for the run's whole life and
    do not go stale the way a computed "still needed" reason can.
    """
    target = target_tier or "an unspecified target"
    rev = (revision or "")[:12] or "an unresolved revision"
    return f"{target} at {rev}"


def _plan_selection(names_cases: bool) -> str:
    """The ``--plan`` fragment a wake's run recipe may or may not carry.

    ``--plan`` selects cases for a stage that names none. A stage that
    already names its own -- pinned, frozen, attached, admitted, or
    directly authored -- would materialize a second, duplicate set of
    obligations beside the ones it credits, so its recipe omits the flag
    entirely rather than printing one the command now refuses.
    """
    return "" if names_cases else " --plan PLAN"


def stage_wait_message(
    *,
    run_id: str,
    stage_name: str,
    item_ref: str,
    target_tier: str,
    revision: str,
    reasons: str,
    route: str,
    names_cases: bool,
    discharge: str | None = None,
    owes_run: bool = True,
) -> str:
    """Name the run, stage, target/revision, item, and who this reaches.

    ``reasons`` is delivered only on the first check that finds this wait
    (later checks reuse the same idempotency key), so the surrounding
    sentence stays true on its own even if ``reasons`` reads stale by the
    time it is read; the status lookup command covers the rest.

    ``discharge`` is the recorded no-obligation (or waiver-backed none)
    statement. When it is set, this member has nothing to run, so the
    body names that fact without asking for a partition read.

    ``owes_run=False`` means ``reasons`` are blockers no case run can clear
    (a pending review, an unsettled acceptance): the body names them and
    their own next commands instead of the run recipe.
    """
    context = _execution_context(target_tier=target_tier, revision=revision)
    addressed = (
        f"{item_ref}'s claim holder"
        if route == HOLDER
        else f"{item_ref}'s project steering seat (its claim holder is gone)"
    )
    if discharge:
        return (
            f"Deployment run {run_id} reached item-scoped QA stage "
            f"{stage_name!r} for {context}. Reaching {addressed}: "
            f"{discharge} Check 'yoke deployment-runs get {run_id}' for "
            "the current state."
        )
    if not owes_run:
        return (
            f"Deployment run {run_id} is waiting at item-scoped QA stage "
            f"{stage_name!r} for {context}. Reaching {addressed}: {item_ref} "
            f"has no case left to run; its stage is blocked on: {reasons}. Run "
            "the next command each blocker names. Re-running `yoke qa plan "
            "run` cannot clear these; with nothing owed it refuses with "
            f"qa_plan_nothing_owed. Check 'yoke deployment-runs get {run_id}' "
            "for the current state."
        )
    launch = partition_launch_command(
        project="PROJECT", subject=item_ref, leg=stage_name, key="KEY",
    )
    return (
        f"Deployment run {run_id} reached item-scoped QA stage {stage_name!r} "
        f"for {context}. Reaching {addressed}: {item_ref} still needs to "
        f"supply this stage's evidence/verdict ({reasons}). Read its partitions "
        "naming BOTH the stage and the member, which is what this stage "
        f"credits: 'yoke qa plan partitions --item {item_ref} --stage "
        f"{stage_name} --deployment-run-id {run_id}{_plan_selection(names_cases)} "
        f"--project PROJECT'. Run free command partitions with 'yoke qa plan run "
        f"--item {item_ref} --stage {stage_name} --deployment-run-id {run_id}"
        f"{_plan_selection(names_cases)} --project PROJECT --partition KEY'. "
        "If steering has already directed shared missions, send your pending "
        "requirements to steering and use the returned evidence for your "
        "member verdict. Otherwise, for each free walk, read requested_level with "
        f"'yoke session-control launch preview --project PROJECT --item {item_ref}'. "
        f"Use that value for LEVEL in '{launch}'. "
        "Omit --item from launch create. Instruct the walker to use only the exact free "
        "partition with delegated QA access. The holder retains its work claim. "
        "Leave other held partitions and their host queues in place. "
        "Supply the full walker instructions from the walking guide. "
        "The stage credits this member's own requirements at this stage. "
        f"{carried_pass_rule(run_id)} "
        "The stage binds the run's own "
        "deployed target, so a plan authored before this release still "
        f"verifies it. {WALK_LAUNCH_GUIDANCE} {HOST_WAIT_TEACHING} Check 'yoke deployment-runs get "
        f"{run_id}' for the current state."
    )


def route_phrase(route: str) -> str:
    """Who a run-scoped notice reached, in the words its body uses."""
    from yoke_core.domain.deployment_run_driver_notice import CREATOR

    if route == DRIVER:
        return "its live driver"
    if route == CREATOR:
        return "the session that started it (no driver is attached to the run)"
    return "the project's steering seat (no driver or starting session is live)"


def run_stage_wait_message(
    *,
    run_id: str,
    stage_name: str,
    target_tier: str,
    revision: str,
    reasons: str,
    route: str,
    names_cases: bool,
) -> str:
    """The run-scoped counterpart to :func:`stage_wait_message`."""
    from yoke_core.domain.deployment_run_recovery_command import qualify_commands, deploy_command

    context = _execution_context(target_tier=target_tier, revision=revision)
    addressed = route_phrase(route)
    return qualify_commands(
        f"Deployment run {run_id} reached run-scoped QA stage {stage_name!r} "
        f"for {context}. Reaching {addressed}: the driver runs automatic cases. "
        f"Review or manual evidence remains pending ({reasons}). Resolve the "
        "named review or evidence requirement, then re-drive the same run with "
        f"`{deploy_command(run_id)}`. Check 'yoke deployment-runs get {run_id}'."
    )


def notify_item_scoped_qa_wait(
    conn: Any,
    *,
    run_id: str,
    stage_name: str,
    item_id: int,
    project_id: int,
    reasons: str,
    names_cases: bool,
    target_tier: str = "",
    revision: str = "",
    target_digest: str = "",
    now: Optional[datetime] = None,
    owes_run: bool = True,
) -> str:
    """Wake the item's claim holder (or steering) that its QA stage is waiting.

    ``""`` means nobody was addressable, ``"undelivered"`` means queued but
    not yet reached, ``"delivered"`` means it reached the recipient —
    matching :func:`push_notice`'s own contract. The idempotency key is
    stable per (run, stage, item, target_digest). Pipeline retries deduplicate
    an uncancelled notice; a cancelled notice or recipient session ended is sent again on the next
    check. A new deploy attempt (a new ``run_id``) or a distinct pinned target within
    the stage's own existing retry/requirement contract (a new
    ``target_digest``) is always a fresh key.
    """
    now = parse_instant(utc_now() if now is None else now)
    from yoke_core.domain.project_identity import render_item_ref
    from yoke_core.domain.qa_plan_empty_roster import member_discharge_statement

    item_ref = render_item_ref(conn, int(item_id))
    discharge = member_discharge_statement(conn, int(item_id), run_id)
    return push_notice(
        conn,
        item_id=item_id,
        project_id=project_id,
        body_for_route=lambda route: stage_wait_message(
            run_id=run_id,
            stage_name=stage_name,
            item_ref=item_ref,
            target_tier=target_tier,
            revision=revision,
            reasons=reasons,
            route=route,
            names_cases=names_cases,
            discharge=discharge,
            owes_run=owes_run,
        ),
        idempotency_key=stage_wait_idempotency_key(
            run_id, stage_name, item_id, target_digest
        ),
        now=now,
    )


def notify_run_scoped_qa_wait(
    conn: Any,
    *,
    run_id: str,
    stage_name: str,
    project_id: int,
    reasons: str,
    names_cases: bool,
    target_tier: str = "",
    revision: str = "",
    target_digest: str = "",
    now: Optional[datetime] = None,
) -> str:
    """Wake the run's live driver (or steering) for a run-scoped wait.

    Same contract as :func:`notify_item_scoped_qa_wait`, addressed to
    whoever is driving the release instead of an attached item.
    """
    return push_run_scoped_notice(
        conn,
        run_id=run_id,
        project_id=project_id,
        body_for_route=lambda route: run_stage_wait_message(
            run_id=run_id,
            stage_name=stage_name,
            target_tier=target_tier,
            revision=revision,
            reasons=reasons,
            route=route,
            names_cases=names_cases,
        ),
        idempotency_key=run_stage_wait_idempotency_key(
            run_id, stage_name, target_digest
        ),
        now=now,
    )


__all__ = [
    "DEPLOYMENT_QA_STAGE_WAIT_PREFIX",
    "RUN_SCOPED_WAIT_TOKEN",
    "notify_item_scoped_qa_wait",
    "notify_run_scoped_qa_wait",
    "run_stage_wait_idempotency_key",
    "run_stage_wait_message",
    "stage_wait_idempotency_key",
    "stage_wait_message",
]
