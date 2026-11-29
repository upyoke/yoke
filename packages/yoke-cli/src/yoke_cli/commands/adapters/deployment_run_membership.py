"""Deployment-run membership and composition CLI adapters."""

from __future__ import annotations

import argparse
from typing import List

from yoke_cli.commands._helpers import (
    add_json_arg,
    add_session_arg,
    dispatch_and_emit,
    item_target,
    parse_or_usage_error,
)
from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.deployment_member_removal_teaching import (
    RED_MEMBER_RECOVERY,
    REMOVAL_EFFECT,
)


ADD_ITEM_USAGE = (
    "yoke deployment-runs add-item RUN-ID PREFIX-N "
    "[--project P] [--intent progress|final] [--requirement-id N ...] "
    "[--session-id S] [--json]"
)
REMOVE_ITEM_USAGE = (
    "yoke deployment-runs remove-item RUN-ID PREFIX-N --reason TEXT "
    "[--project P] [--session-id S] [--json]"
)
VALIDATE_COMPOSITION_USAGE = (
    "yoke deployment-runs validate-composition RUN-ID [--session-id S] [--json]"
)

# A run ships code for more than its own project, and the membership rule
# follows the code. Name where the boundary now is, at the refusal.
CROSS_PROJECT_MEMBERSHIP_NOTE = """\
Membership follows the source the run ships:
  An item may join a run whose project owns it, or whose flow binds that
  item's project through a stage `input_bindings`. The run resolves each
  bound branch once during composition and records the commit, so a bound project's
  delivery-ready items are enrolled against that exact commit and closed out
  by the run that actually shipped them. Check what a flow binds with
  `yoke deployment-flows stages FLOW-ID`, and what a run recorded with
  `yoke deployment-runs get RUN-ID`.

  An item whose project the run ships no source for is refused: no membership
  row, no requirement snapshot, no deployment wake. It stays at its release
  wait until a run that does ship its code carries it.

What the run can do for the member, named on every add:
  Two independent capabilities, and a run can have either, both, or neither.
  It CHECKS a member only through an item-scoped QA stage — that is what runs
  a case against it, freezes its requirement snapshot, and collects its
  evidence. It CLOSES a member only as that item's completion flow, or as
  another project's run carrying this project's source.

  A flow with no item-scoped stage is not a mistake: most delivery runs check
  nothing and close everything they carry. But a run that can do NEITHER
  gives the member nothing and is not free — membership is what holds the
  landing, so while this run is live or succeeded the next start on the
  item's completion flow will not enroll it. The add names that case, the
  flow that can close the item, and how to get there; it does not refuse.
"""


def deployment_runs_add_item(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke deployment-runs add-item",
        usage=ADD_ITEM_USAGE,
        description=(
            "Attach one public item reference whose code the candidate does "
            "not carry but which the run should still deliver. Refused "
            "(item_qa_flow_without_delivery_custody) when the run's flow has "
            "an item-scoped QA stage but takes no delivery custody: such a "
            "member never receives the requirement snapshot item QA proves "
            "against. Refused (deployment_run_member_exists) when the item is "
            "already a member, naming its delivery intent and selection; "
            "nothing is written. Refused while another session is the run's "
            "live driver."
        ),
        epilog=CROSS_PROJECT_MEMBERSHIP_NOTE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("run_id", help="Deployment run id.")
    parser.add_argument("item", help="Item to attach, as PREFIX-N.")
    parser.add_argument(
        "--project",
        help="Project that owns the item; default: resolved from the item.",
    )
    parser.add_argument(
        "--intent",
        choices=("progress", "final"),
        default=None,
        help="final if this run closes the item, progress if it ships part of it.",
    )
    parser.add_argument(
        "--requirement-id",
        type=int,
        action="append",
        default=[],
        help=(
            "Item case requirement id to attach to this member; repeatable. "
            "At item QA entry, single-member plans stay with the holder; shared plans belong to the driver."
        ),
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, ADD_ITEM_USAGE)
    if parsed is None:
        return 2

    def _human_writer(response, stdout, stderr) -> None:
        del stderr
        print((response.result or {}).get("message", ""), file=stdout)

    payload = {"run_id": parsed.run_id}
    if parsed.intent is not None:
        payload["delivery_intent"] = parsed.intent
    if parsed.requirement_id:
        payload["requirement_ids"] = parsed.requirement_id
    return dispatch_and_emit(
        function_id="deployment_runs.add_item",
        target=item_target("item", parsed.item, parsed.project),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_human_writer,
    )


def deployment_runs_remove_item(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke deployment-runs remove-item",
        usage=REMOVE_ITEM_USAGE,
        description=(
            "Take one member that is leaving scope out of a created run, an executing item-QA stage, or a run failed at item-qa-failed, recording "
            f"the reason on the run: cancelled or abandoned work, an operator pull, a retired QA source, or a candidate the run does not contain. {REMOVAL_EFFECT} "
            f"Never remove a red or blocked member to let a run finish. {RED_MEMBER_RECOVERY} "
            "To undo now, run `yoke deployment-runs add-item RUN-ID PREFIX-N` "
            "while this run is still created. "
            "Refused while another session is the run's live driver. "
            "Item-QA removal refuses shared run QA/approval, settled members, and "
            "any stage other than item QA; every unsettled run-bound requirement of the "
            "member is retracted whatever its verdicts, keeping its run history, while standing plans remain. "
            "Removal aborts the member's live QA executions, so a later release starts its checks again. "
            "The holder receives a cancellation notice: QA was not passed and this "
            "run must not trigger its close-out. When a cancelled requirement's "
            "latest verdict is fail or error, the notice names those requirements "
            "and keeps the failure handoff: classify it; a fixable failure is reworked "
            "and re-landed through `yoke merge item` before parking, an external one "
            "records its blocker and parks; otherwise the item rides a later release and "
            "the holder re-parks. "
            "Resume a failed run with `yoke --env CONTROL-PLANE watch deploy -- RUN-ID`; every other failed stage refuses removal. "
            "A member never needs remove-item to leave a frozen run: resume and "
            "settlement both set aside, for a later release, a member whose current "
            "candidate is definitely outside the frozen lineage, keeping its QA for the "
            "next run that enrolls it; this covers a member reopened for rework after the run "
            "deployed. A reopened member whose candidate is contained stays, and "
            "unknown containment still blocks by name."
        ),
    )
    parser.add_argument("run_id", help="Deployment run id.")
    parser.add_argument("item", help="Item to remove, as PREFIX-N.")
    parser.add_argument(
        "--reason",
        required=True,
        help="Why the member is removed; recorded on the run.",
    )
    parser.add_argument(
        "--project",
        help="Project that owns the item; default: resolved from the item.",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, REMOVE_ITEM_USAGE)
    if parsed is None:
        return 2

    def _human_writer(response, stdout, stderr) -> None:
        del stderr
        print((response.result or {}).get("message", ""), file=stdout)

    return dispatch_and_emit(
        function_id="deployment_runs.remove_item",
        target=item_target("item", parsed.item, parsed.project),
        payload={"run_id": parsed.run_id, "reason": parsed.reason},
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_human_writer,
    )


def deployment_runs_validate_composition(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke deployment-runs validate-composition",
        usage=VALIDATE_COMPOSITION_USAGE,
        description=(
            "Compose the run now from its candidate and report what "
            "enrolled or why it refused. A flow with an item-scoped QA "
            "stage refuses here, before any stage runs, a run that carries "
            "or owes members without delivery custody "
            "(item_qa_flow_without_delivery_custody), and a memberless run "
            "whose flow is the completion flow for delivery-ready items no "
            "other release holds (item_qa_run_without_members). A memberless "
            "run owing no delivery passes with item_qa_no_member_owes_target. "
            "Refused while another session is the run's live driver."
        ),
    )
    parser.add_argument("run_id", help="Deployment run id.")
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, VALIDATE_COMPOSITION_USAGE)
    if parsed is None:
        return 2

    def _human_writer(response, stdout, stderr) -> None:
        del stderr
        print((response.result or {}).get("message", ""), file=stdout)

    return dispatch_and_emit(
        function_id="deployment_runs.validate_composition",
        target=TargetRef(
            kind="workflow_run",
            workflow_run_id=parsed.run_id,
        ),
        payload={},
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_human_writer,
    )


__all__ = [
    "ADD_ITEM_USAGE",
    "REMOVE_ITEM_USAGE",
    "VALIDATE_COMPOSITION_USAGE",
    "deployment_runs_add_item",
    "deployment_runs_remove_item",
    "deployment_runs_validate_composition",
]
