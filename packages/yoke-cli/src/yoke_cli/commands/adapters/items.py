"""Items get, progress-log, structured-field replace, and lifecycle adapters."""

from __future__ import annotations

from yoke_cli.commands.adapters.lifecycle_skip_arguments import configure_skip_arguments

from yoke_cli.commands.adapters.item_flow_output import (
    compact_item_result,
    render_item_field,
    render_item_instruction_summary,
)

import argparse
from yoke_cli.transport.human_values import write_human
from typing import Any, Dict, List

from yoke_cli.commands._helpers import (
    add_json_arg,
    add_session_arg,
    dispatch_and_emit,
    item_target,
    parse_or_usage_error,
    usage_error,
    add_full_arg,
)
from yoke_cli.commands.adapters.workflow_execution_instructions import (
    render_execution_instruction_block,
)
from yoke_cli.commands.adapters.lifecycle_transition import (
    LIFECYCLE_TRANSITION_USAGE,
    lifecycle_transition,
)
from yoke_cli.commands.text_file import (
    add_stdin_flag,
    add_text_file_pair,
    resolve_text_file,
)
from yoke_contracts.items_projection import render_field_catalog
from yoke_contracts.stdin_input import read_stdin_text


__all__ = [
    "items_get",
    "items_progress_log_append",
    "items_structured_field_replace",
    "lifecycle_transition",
    "lifecycle_skip_record_recoverable_substrate",
    "ITEMS_GET_USAGE",
    "PROGRESS_LOG_USAGE",
    "STRUCTURED_FIELD_USAGE",
    "LIFECYCLE_TRANSITION_USAGE",
    "LIFECYCLE_SKIP_RECORD_RECOVERABLE_SUBSTRATE_USAGE",
]

ITEMS_GET_SYNOPSIS = (
    "yoke items get <PREFIX-N> [field1 field2 ...] "
    "[--section HEADING] [--full] [--project P] [--session-id S] [--json]"
)
ITEMS_GET_CLAIM_NOTE = "Claim holder: yoke claims work holder-get <PREFIX-N>"
ITEMS_GET_USAGE = f"{ITEMS_GET_SYNOPSIS}. {ITEMS_GET_CLAIM_NOTE}"


def items_get(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke items get",
        usage=ITEMS_GET_SYNOPSIS,
        description=render_field_catalog(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("item", help="Item id (PREFIX-N).")
    parser.add_argument(
        "fields",
        nargs="*",
        help="Optional field projection; accepted names listed above.",
    )
    parser.add_argument(
        "--section",
        default=None,
        metavar="HEADING",
        help=(
            "Print only one '## Heading' block of a structured text or "
            "body field; requires exactly one field argument. Read a stored "
            "item section such as Progress Log with yoke items section get."
        ),
    )
    add_full_arg(parser, "all item fields and operator instruction prose")
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, ITEMS_GET_USAGE)
    if parsed is None:
        return 2
    if parsed.section is not None and len(parsed.fields) != 1:
        got = " ".join(parsed.fields) if parsed.fields else "none"
        return usage_error(
            "--section extracts one '## Heading' block from a single "
            f"field, so it takes exactly one field argument (got "
            f"{len(parsed.fields)}: {got}). Split scalar/full fields and "
            "the section into two calls: read the fields with "
            f"'yoke items get {parsed.item} <fields...>', then the "
            f"section with 'yoke items get {parsed.item} <field> "
            f"--section {parsed.section!r}'."
        )
    requested_fields = list(parsed.fields)
    payload: Dict[str, Any] = {"fields": requested_fields}
    if parsed.section is not None:
        payload["section"] = parsed.section

    def _human_writer(response, stdout, stderr) -> None:
        if not response.success:
            return None
        result = response.result or {}
        rules = result.get("execution_instructions") or []
        if parsed.full:
            stdout.write(render_execution_instruction_block(rules))
        elif not requested_fields:
            stdout.write(render_item_instruction_summary(rules, parsed.item))
        if parsed.section is not None:
            if not result.get("section_found"):
                print(
                    f"Advisory: section {parsed.section!r} not found on "
                    f"{parsed.item} field {result.get('field')!r}",
                    file=stderr,
                )
                return None
            content = str(result.get("content") or "")
            if content:
                stdout.write(content)
                if not content.endswith("\n"):
                    stdout.write("\n")
            return None
        fields = result.get("fields")
        if requested_fields and isinstance(fields, dict):
            for field in requested_fields:
                value = fields.get(field)
                text = render_item_field(value)
                if len(requested_fields) > 1:
                    print(f"{field}:", file=stdout)
                stdout.write(text)
                if not text.endswith("\n"):
                    stdout.write("\n")
            return None
        human_result = compact_item_result(result, parsed.item, full=parsed.full)
        write_human(human_result, stdout)
        return None

    return dispatch_and_emit(
        function_id="items.get.run",
        target=item_target("item", parsed.item, parsed.project),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
        human_writer=_human_writer,
    )


PROGRESS_LOG_USAGE = (
    "yoke items progress-log append <PREFIX-N> --headline TEXT "
    "(--content TEXT | --content-file PATH | --stdin) [--source TAG] "
    "[--project P] [--session-id S] [--json]"
)


def items_progress_log_append(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke items progress-log append",
        usage=PROGRESS_LOG_USAGE,
    )
    parser.add_argument("item", help="Item id (PREFIX-N).")
    parser.add_argument(
        "--headline", required=True, metavar="TEXT", help="One-line entry headline."
    )
    content_group = parser.add_mutually_exclusive_group(required=True)
    add_text_file_pair(
        content_group,
        "--content",
        "--content-file",
        dest="content",
        help_text="Current-state checkpoint, at most 4,096 UTF-8 bytes. Write only what changed and the next step; move evidence to artifacts or feedback. Use --content-file to read from a path.",
    )
    add_stdin_flag(content_group, help_text="Read the entry body from stdin.")
    parser.add_argument(
        "--source", default=None, metavar="TAG", help="Optional source tag."
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, PROGRESS_LOG_USAGE)
    if parsed is None:
        return 2
    if parsed.stdin:
        content = read_stdin_text()
    else:
        try:
            content = resolve_text_file(
                parsed.content,
                parsed.content_file,
                "--content-file",
            )
        except ValueError as exc:
            return usage_error(str(exc))
    payload: Dict[str, Any] = {"headline": parsed.headline, "content": content}
    if parsed.source:
        payload["source"] = parsed.source
    return dispatch_and_emit(
        function_id="items.progress_log.append",
        target=item_target("item", parsed.item, parsed.project),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )


STRUCTURED_FIELD_USAGE = (
    "yoke items structured-field replace <PREFIX-N> --field FIELD "
    "(--content TEXT | --content-file PATH | --stdin) "
    "[--source TAG] [--force] [--project P] [--session-id S] [--json]"
)


def items_structured_field_replace(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke items structured-field replace",
        usage=STRUCTURED_FIELD_USAGE,
    )
    parser.add_argument("item", help="Item id (PREFIX-N).")
    parser.add_argument("--field", required=True, help="Structured field name.")
    content_group = parser.add_mutually_exclusive_group(required=True)
    add_text_file_pair(
        content_group,
        "--content",
        "--content-file",
        dest="content",
        help_text="New field content. Use --content-file to read from a path.",
    )
    content_group.add_argument(
        "--stdin",
        action="store_true",
        help="Read new field content from stdin.",
    )
    parser.add_argument(
        "--source", default="", metavar="TAG", help="Optional source tag."
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow new content under half the lines of a field that has 10 "
        "or more (use sparingly). An empty write is always refused.",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, STRUCTURED_FIELD_USAGE)
    if parsed is None:
        return 2
    if parsed.stdin:
        content = read_stdin_text()
    else:
        try:
            content = resolve_text_file(
                parsed.content,
                parsed.content_file,
                "--content-file",
            )
        except ValueError as exc:
            return usage_error(str(exc))
    payload: Dict[str, Any] = {
        "field": parsed.field,
        "content": content,
        "source": parsed.source,
        "force": bool(parsed.force),
    }
    return dispatch_and_emit(
        function_id="items.structured_field.replace",
        target=item_target("item", parsed.item, parsed.project),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )


LIFECYCLE_SKIP_RECORD_RECOVERABLE_SUBSTRATE_USAGE = (
    "yoke lifecycle skip record-recoverable-substrate <PREFIX-N> "
    "--chain-step N --project P --routed-action ACTION "
    "--failure-class CLASS --remediation-owner OWNER "
    "[--current-status STATUS] [--useful-work-began] "
    "[--session-id S] [--json]"
)


def lifecycle_skip_record_recoverable_substrate(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke lifecycle skip record-recoverable-substrate",
        usage=LIFECYCLE_SKIP_RECORD_RECOVERABLE_SUBSTRATE_USAGE,
    )
    configure_skip_arguments(parser)
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(
        parser,
        args,
        LIFECYCLE_SKIP_RECORD_RECOVERABLE_SUBSTRATE_USAGE,
    )
    if parsed is None:
        return 2
    payload: Dict[str, Any] = {
        "chain_step": parsed.chain_step,
        "project": parsed.project,
        "routed_action": parsed.routed_action,
        "failure_class": parsed.failure_class,
        "remediation_owner": parsed.remediation_owner,
        "useful_work_began": parsed.useful_work_began,
    }
    if parsed.current_status:
        payload["current_status"] = parsed.current_status
    return dispatch_and_emit(
        function_id="lifecycle.skip.record_recoverable_substrate",
        target=item_target("item", parsed.item, parsed.project),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )
