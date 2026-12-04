"""``yoke qa ...`` write flag adapters."""

from __future__ import annotations

import argparse
from yoke_cli.transport.human_values import write_human
from typing import Any, Dict, List, TextIO

from yoke_cli.commands._helpers import (
    add_json_arg,
    add_session_arg,
    dispatch_and_emit,
    parse_or_usage_error,
    usage_error,
)
from yoke_cli.commands.text_file import (
    add_stdin_flag,
    add_text_file_pair,
    resolve_one_text_source,
)
from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.api.function_call import FunctionCallResponse
from yoke_cli.commands.adapters.qa_browser import AGENT_UNDETERMINED_HELP


__all__ = [
    "qa_requirement_update",
    "qa_requirement_waive",
    "qa_run_record_verdict",
    "QA_REQUIREMENT_UPDATE_USAGE",
    "QA_REQUIREMENT_WAIVE_USAGE",
    "QA_RUN_RECORD_VERDICT_USAGE",
    "USAGE_BY_FUNCTION_ID",
]


QA_REQUIREMENT_UPDATE_USAGE = (
    "yoke qa requirement update --requirement-id N --field FIELD "
    "(--value VALUE | --content-file PATH | --stdin | --null) "
    "[--session-id S] [--json]"
)


def qa_requirement_update(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke qa requirement update",
        usage=QA_REQUIREMENT_UPDATE_USAGE,
    )
    parser.add_argument(
        "--requirement-id",
        dest="requirement_id",
        type=int,
        required=True,
        metavar="N",
        help="QA requirement id.",
    )
    parser.add_argument(
        "--field",
        required=True,
        metavar="FIELD",
        help=(
            "Updatable field: success_policy, blocking_mode, target_env, "
            "capability_requirements, suite_id, qa_phase, "
            "workflow_transition_id, method_config, wake_path, wake_evidence, "
            "starting_state. Mark a live case manual with wake_evidence first, "
            "then wake_path manual. starting_state takes a JSON object "
            '\'{"starting_state":"baseline","host_baseline":"fresh-host"}\') '
            "and is open only before anything has run the case. A field outside the set "
            "is refused by name with the allowlist the engine holds."
        ),
    )
    value_group = parser.add_mutually_exclusive_group(required=True)
    value_group.add_argument(
        "--value", default=None, metavar="VALUE", help="New value (string)."
    )
    value_group.add_argument(
        "--content-file",
        dest="value_file",
        default=None,
        metavar="PATH",
        help="Read the new value from a path.",
    )
    add_stdin_flag(value_group, help_text="Read the new value from stdin.")
    value_group.add_argument(
        "--null", action="store_true", help="Set the field to null."
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, QA_REQUIREMENT_UPDATE_USAGE)
    if parsed is None:
        return 2
    payload: Dict[str, Any] = {"field": parsed.field}
    if parsed.null:
        payload["value"] = None
    else:
        try:
            payload["value"] = resolve_one_text_source(
                positional=parsed.value,
                file_path=parsed.value_file,
                stdin=parsed.stdin,
                positional_label="--value",
                file_flag="--content-file",
            )
        except ValueError as exc:
            return usage_error(str(exc))
    return dispatch_and_emit(
        function_id="qa.requirement.update",
        target=TargetRef(
            kind="qa_requirement",
            qa_requirement_id=int(parsed.requirement_id),
        ),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )


QA_REQUIREMENT_WAIVE_USAGE = (
    "yoke qa requirement waive --requirement-id N "
    "(--rationale TEXT | --content-file PATH | --stdin) "
    "[--source operator|agent] [--force] [--session-id S] [--json]"
)


def _write_waive_result(
    response: FunctionCallResponse,
    stdout: TextIO,
    _stderr: TextIO,
) -> None:
    result = response.result
    if "requirement_id" in result and "source" in result:
        print(
            f"Waived requirement {result['requirement_id']} "
            f"(source={result['source']})",
            file=stdout,
        )
    else:
        write_human(result, stdout)


def qa_requirement_waive(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke qa requirement waive",
        usage=QA_REQUIREMENT_WAIVE_USAGE,
        epilog=(
            "Record the operator's decision with --source operator and its rationale. "
            "The recorder must hold the item work claim, a live steering seat covering "
            "the item, or be the live driver of its requirement's run; on a "
            "standalone plan run that has ended, a live project steering seat. "
            "Agent-sourced "
            "waivers retain the normal QA subject claim rule. A retracted, superseded "
            "or replaced requirement no longer counts: waiving it refuses with "
            "requirement_not_live and names the live copy of the same case to waive "
            "instead, or says none is left. A row whose successor link fails the "
            "correction-graph check (replacement_graph_invalid) still counts and "
            "still waives; that waiver is the graph error's named repair."
        ),
    )
    parser.add_argument(
        "--requirement-id",
        dest="requirement_id",
        type=int,
        required=True,
        metavar="N",
        help="QA requirement id.",
    )
    rationale_group = parser.add_mutually_exclusive_group(required=True)
    add_text_file_pair(
        rationale_group,
        "--rationale",
        "--content-file",
        dest="rationale",
        help_text="Reason this requirement is waived.",
        file_help="Read the waiver rationale from a path.",
    )
    add_stdin_flag(rationale_group, help_text="Read the waiver rationale from stdin.")
    parser.add_argument(
        "--source",
        choices=("operator", "agent"),
        default="agent",
        help="Who authorizes the waiver: operator or agent; default: agent.",
    )
    parser.add_argument(
        "--force", action="store_true", help="Required to waive a blocking requirement."
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, QA_REQUIREMENT_WAIVE_USAGE)
    if parsed is None:
        return 2
    try:
        rationale = resolve_one_text_source(
            positional=parsed.rationale,
            file_path=parsed.rationale_file,
            stdin=parsed.stdin,
            positional_label="--rationale",
            file_flag="--content-file",
        )
    except ValueError as exc:
        return usage_error(str(exc))
    return dispatch_and_emit(
        function_id="qa.requirement.waive",
        target=TargetRef(
            kind="qa_requirement",
            qa_requirement_id=int(parsed.requirement_id),
        ),
        payload={
            "rationale": rationale,
            "source": parsed.source,
            "force": bool(parsed.force),
        },
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_write_waive_result,
    )


QA_RUN_RECORD_VERDICT_USAGE = (
    "yoke qa run record-verdict --requirement-id N "
    "--performed-by WHO --verdict VERDICT "
    "[--verdict-reason REASON] [--raw-result JSON] "
    "[--duration-ms N] [--session-id S] [--json]"
)


def qa_run_record_verdict(args: List[str]) -> int:
    from yoke_contracts.qa_verdicts import VALID_VERDICTS

    parser = argparse.ArgumentParser(
        prog="yoke qa run record-verdict",
        usage=QA_RUN_RECORD_VERDICT_USAGE,
        epilog=(
            "A pass on a blocking, unwaived requirement must name the tree it "
            "verified: --raw-result is JSON carrying "
            '{"verification_tree": {"head_sha": "<full commit sha>"}} beside '
            "the evidence (for example the CI run id or URL); prose alone is "
            "refused. A browser-inspection review passes no --raw-result: the "
            "capture already names its commit. "
            + AGENT_UNDETERMINED_HELP
            + " This one-shot command has no artifact surface, so it refuses "
            "agent undetermined. A deployment stage credits a pass only with "
            "evidence on its run; attach it after recording: yoke qa artifact "
            "add --requirement-id N --run-id RUN --artifact-type command_output "
            "--content-file PATH. A bare pass refuses passed_without_evidence."
        ),
    )
    parser.add_argument(
        "--requirement-id",
        dest="requirement_id",
        type=int,
        required=True,
        metavar="N",
        help="QA requirement id.",
    )
    parser.add_argument(
        "--performed-by",
        dest="performed_by",
        required=True,
        metavar="WHO",
        help="Who or what ran the QA check.",
    )
    parser.add_argument(
        "--verdict",
        required=True,
        choices=VALID_VERDICTS,
        metavar="VERDICT",
        help=f"The QA verdict: {', '.join(VALID_VERDICTS)}.",
    )
    parser.add_argument(
        "--verdict-reason",
        dest="verdict_reason",
        metavar="REASON",
        help="Why the verdict is undetermined; see below.",
    )
    parser.add_argument(
        "--raw-result",
        dest="raw_result",
        default=None,
        metavar="JSON",
        help=(
            "Result payload. Required as JSON naming "
            "verification_tree.head_sha for a blocking pass; see below."
        ),
    )
    parser.add_argument(
        "--duration-ms",
        dest="duration_ms",
        type=int,
        default=None,
        metavar="N",
        help="Optional duration in milliseconds.",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, QA_RUN_RECORD_VERDICT_USAGE)
    if parsed is None:
        return 2
    payload: Dict[str, Any] = {
        "performed_by": parsed.performed_by,
        "verdict": parsed.verdict,
    }
    if parsed.verdict_reason is not None:
        payload["verdict_reason"] = parsed.verdict_reason
    if parsed.raw_result is not None:
        payload["raw_result"] = parsed.raw_result
    if parsed.duration_ms is not None:
        payload["duration_ms"] = int(parsed.duration_ms)
    return dispatch_and_emit(
        function_id="qa.run.record_verdict",
        target=TargetRef(
            kind="qa_requirement",
            qa_requirement_id=int(parsed.requirement_id),
        ),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )


USAGE_BY_FUNCTION_ID = {
    "qa.requirement.update": QA_REQUIREMENT_UPDATE_USAGE,
    "qa.requirement.waive": QA_REQUIREMENT_WAIVE_USAGE,
    "qa.run.record_verdict": QA_RUN_RECORD_VERDICT_USAGE,
}
