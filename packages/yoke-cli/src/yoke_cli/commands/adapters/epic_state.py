"""``yoke workflow-item epic-task ...`` state/read flag adapters.

Four adapters covering the remaining ``workflow_item.epic_task.*``
shapes: ``body_get``, ``update_status``, ``simulation_upsert``,
``submission_receipt_get``. Sibling of
:mod:`yoke_cli.commands.adapters.epic_task`; the review family lives in
:mod:`yoke_cli.commands.adapters.epic_review`.

``USAGE_BY_FUNCTION_ID`` feeds the facade's ``ADAPTER_USAGE`` map.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Dict, List

from yoke_cli.commands._helpers import (
    add_json_arg,
    add_session_arg,
    dispatch_and_emit,
    parse_or_usage_error,
    usage_error,
)
from yoke_cli.commands.text_file import add_text_file_pair, resolve_text_file
from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.stdin_input import read_stdin_text


__all__ = [
    "epic_task_body_get",
    "epic_task_update_status",
    "epic_task_simulation_upsert",
    "epic_task_submission_receipt_get",
    "EPIC_TASK_BODY_GET_USAGE",
    "EPIC_TASK_UPDATE_STATUS_USAGE",
    "EPIC_TASK_SIMULATION_UPSERT_USAGE",
    "EPIC_TASK_SUBMISSION_RECEIPT_GET_USAGE",
    "USAGE_BY_FUNCTION_ID",
]


def _epic_target_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--epic", required=True, metavar="PREFIX-N", help="Epic item id (PREFIX-N)."
    )
    parser.add_argument(
        "--task-num",
        dest="task_num",
        type=int,
        required=True,
        metavar="N",
        help="Task number within the epic, counting from 1.",
    )


def _epic_task_target(parsed) -> TargetRef:
    return TargetRef(
        kind="epic_task",
        public_ref=parsed.epic,
        task_num=int(parsed.task_num),
    )


# ---------------------------------------------------------------------------
# workflow_item.epic_task.body_get
# ---------------------------------------------------------------------------

EPIC_TASK_BODY_GET_USAGE = (
    "yoke workflow-item epic-task body-get --epic PREFIX-N --task-num N "
    "[--output-file PATH] [--full] [--session-id S] [--json]"
)


def epic_task_body_get(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke workflow-item epic-task body-get",
        usage=EPIC_TASK_BODY_GET_USAGE,
        description=(
            "Print one epic task's text exactly as stored. --output-file writes "
            "it to a file instead, for a later file read; it cannot be used "
            "with --json. "
            "Example: yoke workflow-item epic-task body-get "
            "--epic PREFIX-N --task-num 3"
        ),
    )
    _epic_target_flags(parser)
    parser.add_argument(
        "--output-file",
        dest="output_file",
        default=None,
        metavar="PATH",
        help="Write the text to this file instead of stdout.",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, EPIC_TASK_BODY_GET_USAGE)
    if parsed is None:
        return 2
    if parsed.output_file and parsed.json_mode:
        return usage_error("--output-file and --json are mutually exclusive")

    def _writer(response, stdout, stderr) -> None:
        body = (response.result or {}).get("body", "")
        if parsed.output_file:
            Path(parsed.output_file).write_text(body, encoding="utf-8")
        else:
            stdout.write(f"{body}\n")

    return dispatch_and_emit(
        function_id="workflow_item.epic_task.body_get",
        target=_epic_task_target(parsed),
        payload={},
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_writer,
        machine_mode=bool(parsed.output_file),
    )


# ---------------------------------------------------------------------------
# workflow_item.epic_task.update_status
# ---------------------------------------------------------------------------

EPIC_TASK_UPDATE_STATUS_USAGE = (
    "yoke workflow-item epic-task update-status --epic PREFIX-N --task-num N "
    "--status STATUS [--session-id S] [--json]"
)


def epic_task_update_status(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke workflow-item epic-task update-status",
        usage=EPIC_TASK_UPDATE_STATUS_USAGE,
        description=(
            "Set a lifecycle status on one epic task and update its GitHub "
            "label. Final success statuses are set only by the pipeline and "
            "are refused here. Example: yoke "
            "workflow-item epic-task update-status --epic PREFIX-N "
            "--task-num 3 --status planned"
        ),
    )
    _epic_target_flags(parser)
    parser.add_argument(
        "--status", required=True, help="New task status, a lifecycle status name."
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, EPIC_TASK_UPDATE_STATUS_USAGE)
    if parsed is None:
        return 2

    def _writer(response, stdout, stderr) -> None:
        stdout.write(f"{(response.result or {}).get('message', '')}\n")

    return dispatch_and_emit(
        function_id="workflow_item.epic_task.update_status",
        target=_epic_task_target(parsed),
        payload={"status": parsed.status},
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_writer,
    )


# ---------------------------------------------------------------------------
# workflow_item.epic_task.simulation_upsert
# ---------------------------------------------------------------------------

EPIC_TASK_SIMULATION_UPSERT_USAGE = (
    "yoke workflow-item epic-task simulation-upsert --epic PREFIX-N --phase PHASE "
    "(--body TEXT | --body-file PATH | --stdin) [--head-sha COMMIT] [--session-id S] [--json]"
)


def epic_task_simulation_upsert(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke workflow-item epic-task simulation-upsert",
        usage=EPIC_TASK_SIMULATION_UPSERT_USAGE,
        description=(
            "Save a Simulator report for one epic phase as QA evidence. It "
            "covers the whole epic, so there is no --task-num. The verdict "
            "(CLEAN or GAPS FOUND) is read from the report's SIMULATION / EPIC "
            "headers, and every attempt for the phase is kept. Returns "
            "public_ref, phase, message, requirement_id, run_id, verdict and "
            "verified=true once the saved run reads back. "
            "Example: yoke workflow-item epic-task simulation-upsert "
            "--epic PREFIX-N --phase plan --body-file /tmp/sim-report.md"
        ),
    )
    parser.add_argument(
        "--epic", required=True, metavar="PREFIX-N", help="Epic item id (PREFIX-N)."
    )
    parser.add_argument(
        "--phase", required=True, help="Simulation phase (e.g. plan, integration)."
    )
    parser.add_argument(
        "--head-sha",
        metavar="COMMIT",
        help=(
            "Commit the report checked. Required unless the epic has "
            "a clean, claimed lane to read it from."
        ),
    )
    body_group = parser.add_mutually_exclusive_group(required=True)
    add_text_file_pair(
        body_group,
        "--body",
        "--body-file",
        dest="body",
        help_text="Simulation report body (Markdown).",
    )
    body_group.add_argument(
        "--stdin", action="store_true", help="Read body from stdin."
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, EPIC_TASK_SIMULATION_UPSERT_USAGE)
    if parsed is None:
        return 2
    try:
        body = (
            read_stdin_text()
            if parsed.stdin
            else resolve_text_file(
                parsed.body,
                parsed.body_file,
                "--body-file",
            )
        )
    except ValueError as exc:
        return usage_error(str(exc))

    def _writer(response, stdout, stderr) -> None:
        stdout.write(f"{(response.result or {}).get('message', '')}\n")

    return dispatch_and_emit(
        function_id="workflow_item.epic_task.simulation_upsert",
        target=TargetRef(kind="epic_task", public_ref=parsed.epic),
        payload={
            "phase": parsed.phase,
            "body": body,
            **({"head_sha": parsed.head_sha} if parsed.head_sha else {}),
        },
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_writer,
    )


# ---------------------------------------------------------------------------
# workflow_item.epic_task.submission_receipt_get
# ---------------------------------------------------------------------------

EPIC_TASK_SUBMISSION_RECEIPT_GET_USAGE = (
    "yoke workflow-item epic-task submission-receipt-get --epic PREFIX-N "
    "--task-num N [--after-note-count N] [--full] [--session-id S] [--json]"
)


def epic_task_submission_receipt_get(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke workflow-item epic-task submission-receipt-get",
        usage=EPIC_TASK_SUBMISSION_RECEIPT_GET_USAGE,
        description=(
            "Read and check the latest Engineer submission receipt in the "
            "epic's progress notes. Prints PASS|epic|task|note|commit|ts|fields "
            "on success; fails with target_not_found (no receipt) or "
            "receipt_invalid (naming the failing fields). Example: yoke workflow-item epic-task "
            "submission-receipt-get --epic PREFIX-N --task-num 3 "
            "--after-note-count 2"
        ),
    )
    _epic_target_flags(parser)
    parser.add_argument(
        "--after-note-count",
        dest="after_note_count",
        type=int,
        default=0,
        metavar="N",
        help="Only consider progress notes numbered above N (default 0: all notes).",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(
        parser,
        args,
        EPIC_TASK_SUBMISSION_RECEIPT_GET_USAGE,
    )
    if parsed is None:
        return 2

    def _writer(response, stdout, stderr) -> None:
        stdout.write(f"{(response.result or {}).get('receipt', '')}\n")

    return dispatch_and_emit(
        function_id="workflow_item.epic_task.submission_receipt_get",
        target=_epic_task_target(parsed),
        payload={"after_note_count": int(parsed.after_note_count)},
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_writer,
    )


USAGE_BY_FUNCTION_ID: Dict[str, str] = {
    "workflow_item.epic_task.body_get": EPIC_TASK_BODY_GET_USAGE,
    "workflow_item.epic_task.update_status": EPIC_TASK_UPDATE_STATUS_USAGE,
    "workflow_item.epic_task.simulation_upsert": EPIC_TASK_SIMULATION_UPSERT_USAGE,
    "workflow_item.epic_task.submission_receipt_get": EPIC_TASK_SUBMISSION_RECEIPT_GET_USAGE,
}
