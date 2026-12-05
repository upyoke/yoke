"""CLI adapters for operator-authored workflow execution instructions.

Also home of the shared renderer that prepends the resolved-instruction
operator block above item body / detail output.
"""

from __future__ import annotations

import argparse
from typing import Any, Callable, Dict, List

from yoke_cli.commands._helpers import (
    add_full_arg,
    add_json_arg,
    add_session_arg,
    detail_of,
    dispatch_and_emit,
    parse_or_usage_error,
)
from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.read_detail import DETAIL_FULL
from yoke_cli.commands.adapters.workflow_instruction_delivery_args import (
    _delivery_args,
    _delivery_payload,
)
from yoke_cli.commands.adapters.workflow_instruction_list import instruction_list_writer
from yoke_contracts.stdin_input import read_stdin_text

EXECUTION_INSTRUCTION_BLOCK_HEADER = (
    "# Workflow Execution Instructions (operator-authored — obey these)"
)
DESCRIPTOR_BLOCK_HEADER = (
    "# Workflow Execution Instructions bound to this scope (obey these; "
    "read them in full before authoring)"
)


def render_execution_instruction_block(instructions: List[Dict[str, Any]]) -> str:
    """Render the labeled operator block readers prepend above item content."""
    if not instructions:
        return ""
    lines = [EXECUTION_INSTRUCTION_BLOCK_HEADER, ""]
    for instruction in instructions:
        lines.append(str(instruction.get("content") or "").rstrip())
        lines.append("")
    return "\n".join(lines) + "\n"


_DELIVERY_NOTE = (
    "Select at least one delivery point; When entering stage requires a "
    "stage bucket. When creating release reaches deployment-runs create for "
    "a scoped project, any workflow scope. Creation defaults to Before creation + On every read; "
    "edits preserve omitted settings."
)


def _instruction_content(parsed: argparse.Namespace) -> str | None:
    if parsed.stdin:
        return read_stdin_text()
    return parsed.content


def _dispatch(
    args: List[str],
    *,
    tokens: str,
    configure: Callable[[argparse.ArgumentParser], None] | None,
    function_id: str,
    payload: Callable[[argparse.Namespace], dict],
    human_writer: Callable[[Any, Any, Any], None] | None = None,
    description: str | None = None,
) -> int:
    usage = USAGE_BY_FUNCTION_ID[function_id]
    parser = argparse.ArgumentParser(
        prog=f"yoke {tokens}",
        usage=usage,
        description=description,
    )
    if configure is not None:
        configure(parser)
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, usage)
    if parsed is None:
        return 2
    return dispatch_and_emit(
        function_id=function_id,
        target=TargetRef(kind="global"),
        payload=payload(parsed),
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=human_writer,
    )


def _content_args(parser: argparse.ArgumentParser) -> None:
    _delivery_args(parser)
    parser.add_argument("--content", metavar="TEXT", help="Instruction prose.")
    parser.add_argument(
        "--stdin",
        action="store_true",
        help="Read the instruction prose from stdin instead of --content.",
    )


def workflow_execution_instruction_create(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction create",
        configure=_content_args,
        function_id="workflow.execution_instruction.create",
        description=_DELIVERY_NOTE,
        payload=lambda parsed: {
            "content": _instruction_content(parsed) or "",
            **_delivery_payload(parsed),
        },
    )


def _update_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "instruction_id", type=int, metavar="ID", help="Instruction to update."
    )
    _content_args(parser)


def workflow_execution_instruction_update(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction update",
        configure=_update_args,
        function_id="workflow.execution_instruction.update",
        description=_DELIVERY_NOTE,
        payload=lambda parsed: {
            "instruction_id": parsed.instruction_id,
            "content": _instruction_content(parsed) or "",
            **_delivery_payload(parsed),
        },
    )


def _set_scope_args(parser: argparse.ArgumentParser) -> None:
    _delivery_args(parser)
    parser.add_argument(
        "instruction_id", type=int, metavar="ID", help="Instruction to scope."
    )
    parser.add_argument(
        "--all-workflows",
        action="store_true",
        help="Apply to every workflow, current and future.",
    )
    parser.add_argument(
        "--workflow",
        action="append",
        default=[],
        dest="workflows",
        metavar="W",
        help="Workflow id to bind; repeatable.",
    )
    parser.add_argument(
        "--all-projects",
        action="store_true",
        help="Apply to every project, current and future.",
    )
    parser.add_argument(
        "--project-id",
        action="append",
        type=int,
        default=[],
        dest="project_ids",
        metavar="N",
        help="Project id to bind; repeatable.",
    )


def workflow_execution_instruction_set_scope(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction set-scope",
        configure=_set_scope_args,
        function_id="workflow.execution_instruction.set_scope",
        description=_DELIVERY_NOTE,
        payload=lambda parsed: {
            "instruction_id": parsed.instruction_id,
            "applies_to_all_workflows": parsed.all_workflows,
            "workflow_ids": parsed.workflows,
            "applies_to_all_projects": parsed.all_projects,
            "project_ids": parsed.project_ids,
            **_delivery_payload(parsed),
        },
    )


def workflow_execution_instruction_list(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction list",
        configure=lambda parser: add_full_arg(
            parser, "the complete instruction content"
        ),
        function_id="workflow.execution_instruction.list",
        payload=lambda _parsed: {},
        human_writer=instruction_list_writer(args, render_instruction_descriptors),
    )


def _resolve_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--workflow", metavar="W",
        help="Workflow to resolve for; required except for when_creating_release.",
    )
    parser.add_argument(
        "--project", required=True, metavar="P", help="Project to resolve for."
    )
    parser.add_argument(
        "--delivery-point",
        default="before_creation",
        metavar="POINT",
        help="before_creation (default), on_every_read, when_entering_stage, "
        "or when_creating_release.",
    )
    parser.add_argument(
        "--stage-bucket",
        metavar="BUCKET",
        help="Live or entered bucket for stage delivery.",
    )
    add_full_arg(parser, "the instruction prose a filer must read and obey")


def render_instruction_descriptors(descriptors: List[Dict[str, Any]]) -> str:
    """List what binds this scope, and the command that serves the prose."""
    if not descriptors:
        return "No operator execution instructions apply to this scope.\n"
    lines = [DESCRIPTOR_BLOCK_HEADER, ""]
    for descriptor in descriptors:
        lines.append(f"  {descriptor.get('id')}  {descriptor.get('title') or ''}")
    lines.extend(["", f"Read them in full: {descriptors[0].get('read') or ''}", ""])
    return "\n".join(lines)


def _resolved_instructions_writer(response, stdout, stderr) -> None:
    del stderr
    if not response.success:
        return
    result = response.result or {}
    instructions = result.get("execution_instructions") or []
    if result.get("detail") == DETAIL_FULL:
        stdout.write(render_execution_instruction_block(instructions))
        return
    stdout.write(render_instruction_descriptors(instructions))


def workflow_execution_instruction_resolve(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction resolve",
        configure=_resolve_args,
        function_id="workflow.execution_instruction.resolve",
        payload=lambda parsed: {
            **({"workflow": parsed.workflow} if parsed.workflow else {}),
            "project": parsed.project,
            "detail": detail_of(parsed),
            **(
                {"delivery_point": parsed.delivery_point}
                if parsed.delivery_point != "before_creation"
                else {}
            ),
            **({"stage_bucket": parsed.stage_bucket} if parsed.stage_bucket else {}),
        },
        human_writer=_resolved_instructions_writer,
    )


def workflow_execution_instruction_delete(args: List[str]) -> int:
    return _dispatch(
        args,
        tokens="workflow execution-instruction delete",
        configure=lambda parser: parser.add_argument(
            "instruction_id", type=int, metavar="ID", help="Instruction to delete."
        ),
        function_id="workflow.execution_instruction.delete",
        payload=lambda parsed: {"instruction_id": parsed.instruction_id},
    )


_DELIVERY_USAGE = (
    "[--before-creation | --no-before-creation] "
    "[--on-every-read | --no-on-every-read] "
    "[--when-entering-stage | --no-when-entering-stage] "
    "[--when-creating-release | --no-when-creating-release] "
    "[--stage-bucket BUCKET ... | --clear-stage-buckets]"
)
_TAIL = "[--session-id S] [--json]"
USAGE_BY_FUNCTION_ID = {
    "workflow.execution_instruction.create": (
        "yoke workflow execution-instruction create (--content TEXT | --stdin) "
        f"{_DELIVERY_USAGE} {_TAIL}"
    ),
    "workflow.execution_instruction.update": (
        "yoke workflow execution-instruction update ID (--content TEXT | --stdin) "
        f"{_DELIVERY_USAGE} {_TAIL}"
    ),
    "workflow.execution_instruction.set_scope": (
        "yoke workflow execution-instruction set-scope ID "
        "[--all-workflows] [--workflow W ...] "
        f"[--all-projects] [--project-id N ...] {_DELIVERY_USAGE} {_TAIL}"
    ),
    "workflow.execution_instruction.list": (
        f"yoke workflow execution-instruction list [--full] {_TAIL}"
    ),
    "workflow.execution_instruction.resolve": (
        "yoke workflow execution-instruction resolve [--workflow W] --project P "
        f"[--delivery-point POINT] [--stage-bucket BUCKET] [--full] {_TAIL}"
    ),
    "workflow.execution_instruction.delete": (
        f"yoke workflow execution-instruction delete ID {_TAIL}"
    ),
}


def write_transition_instructions(response, stdout, stderr) -> None:
    """Serve entry instructions in full; retain the transition receipt."""
    from yoke_cli.transport.human_values import write_human

    del stderr
    result = dict(response.result or {})
    stdout.write(
        render_execution_instruction_block(
            result.pop("execution_instructions", []) or []
        )
    )
    write_human(result, stdout)


def write_item_content(response, stdout, stderr) -> None:
    """Print only the requested section or Progress Log text."""
    del stderr
    if not response.success:
        return
    result = response.result or {}
    text = str(result.get("content") or "")
    stdout.write(text)
    if text and not text.endswith("\n"):
        stdout.write("\n")
