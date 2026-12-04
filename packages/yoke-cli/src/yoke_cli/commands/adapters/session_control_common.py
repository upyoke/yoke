"""Shared parsing and rendering for fleet session-control commands."""

from __future__ import annotations

import argparse
import json
from typing import Any, TextIO

from yoke_contracts.session_control.liveness import LIVENESS_CHOICES

from yoke_cli.commands.adapters.session_control_human_output import (
    write_message_result as write_human_message_result,
)
from yoke_cli.commands.adapters.session_control_launch_output import (
    write_launch_result as write_human_launch_result,
)
from yoke_contracts.stdin_input import read_stdin_text


#: Union anchors first, in the order a reader should reach for them: the
#: work addresses its own holder, so --item leads and --session is the
#: fallback for a recipient no claim names.
SELECTOR_ARGUMENTS = (
    ("public_refs", "--item"),
    ("actors", "--actor"),
    ("epic_tasks", "--epic-task"),
    ("process_keys", "--process"),
    ("projects", "--project"),
    ("session_ids", "--session"),
    ("executor_families", "--executor"),
    ("executor_surfaces", "--surface"),
    ("work_roles", "--role"),
    ("execution_levels", "--execution-level"),
    ("worktree_lanes", "--worktree"),
    ("machine_ids", "--machine"),
    ("liveness", "--liveness"),
    ("exclude_session_ids", "--exclude-session"),
)

#: The value placeholder each selector flag shows in help and usage.
SELECTOR_METAVARS = {
    "public_refs": "PREFIX-N",
    "actors": "ACTOR",
    "epic_tasks": "ITEM:N",
    "process_keys": "KEY",
    "projects": "P",
    "session_ids": "S",
    "executor_families": "FAMILY",
    "executor_surfaces": "SURFACE",
    "work_roles": "ROLE",
    "execution_levels": "LEVEL",
    "worktree_lanes": "LANE",
    "machine_ids": "MACHINE",
    "liveness": "|".join(LIVENESS_CHOICES),
    "exclude_session_ids": "S",
}

#: The selector part of a usage line: anchors add recipients, filters narrow them.
SELECTOR_SYNOPSIS = (
    "(--item PREFIX-N | --actor ACTOR | --epic-task ITEM:N | --process KEY | "
    "--project P | --session S | --universe | --steering | --steering-scope JSON) "
    "[--executor FAMILY] [--surface SURFACE] [--role ROLE] "
    "[--execution-level LEVEL] [--worktree LANE] [--machine MACHINE] "
    f"[--liveness {'|'.join(LIVENESS_CHOICES)}] [--exclude-session S]"
)
SELECTOR_HELP = (
    "Anchors add recipients; pass one or more: --item, --actor, --epic-task,\n"
    "--process, --project, --session, --universe, --steering, --steering-scope.\n"
    "Filters keep only matching recipients: --executor, --surface, --role,\n"
    "--execution-level, --worktree, --machine, --liveness, --exclude-session."
)


#: The shape --steering-scope names, quoted for a shell.
STEERING_SCOPE_EXAMPLE = "'{\"project_id\": 1}'"


def steering_scope_argument(raw: str) -> dict[str, Any]:
    """Decode --steering-scope, naming the shape it must have when it is not."""
    try:
        scope = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(
            f"--steering-scope must be a JSON object such as "
            f"{STEERING_SCOPE_EXAMPLE}; {exc}"
        ) from exc
    if not isinstance(scope, dict):
        raise argparse.ArgumentTypeError(
            f"--steering-scope must be a JSON object such as {STEERING_SCOPE_EXAMPLE}"
        )
    return scope


def add_selector_arguments(parser: argparse.ArgumentParser) -> None:
    """Add union anchors followed by intersecting recipient filters."""
    anchor_help = {
        "actors": (
            "ANCHOR (union). Human organization member by exact actor id or "
            "registered resolution label (repeatable)."
        ),
        "public_refs": (
            "ANCHOR (union). Item whose current holder is a recipient "
            "(repeatable). The address to prefer: one live claim, one "
            "holder, no id to copy."
        ),
        "epic_tasks": "ANCHOR (union). Epic task as QUALIFIED-ITEM:TASK.",
        "process_keys": "ANCHOR (union). Claimed process key (repeatable).",
        "projects": (
            "ANCHOR. Broadcast to present project sessions with tool activity. Messages exclude "
            "the sender and refuse combining --project with --item, "
            "--epic-task, --process or --session; drop --project; the item "
            "ref already names its project."
        ),
        "session_ids": (
            "ANCHOR (union). Exact whole top-level Yoke session id "
            "(repeatable). For a recipient no claim addresses; prefixes "
            "collide, so never assemble, pad, or complete one."
        ),
    }
    filter_help = {
        "executor_families": "FILTER. Keep recipients from this executor family.",
        "executor_surfaces": "FILTER. Keep recipients on this exact surface (repeatable).",
        "work_roles": "FILTER. Keep recipients with this work role (repeatable).",
        "execution_levels": "FILTER. Keep recipients in this execution level (repeatable).",
        "worktree_lanes": "FILTER. Keep recipients on this worktree or branch (repeatable).",
        "machine_ids": "FILTER. Keep recipients on this machine (repeatable).",
        "liveness": (
            "FILTER. Keep recipients in this liveness state (repeatable). "
            "--project and --universe default to present, working/between-turns sessions "
            "unless this selects legacy states; 'all' restores every state."
        ),
        "exclude_session_ids": "FILTER. Remove this exact session from the result (repeatable).",
    }
    for dest, flag in SELECTOR_ARGUMENTS:
        parser.add_argument(
            flag,
            dest=dest,
            action="append",
            default=[],
            metavar=SELECTOR_METAVARS[dest],
            choices=LIVENESS_CHOICES if dest == "liveness" else None,
            help=anchor_help.get(dest) or filter_help[dest],
        )
    parser.add_argument(
        "--universe",
        action="store_true",
        help=(
            "ANCHOR (union). Every visible session; exact preview "
            "confirmation may apply."
        ),
    )
    parser.add_argument(
        "--steering",
        action="store_true",
        help=(
            "ANCHOR (union). The steering ROLE covering the work you hold — "
            "no argument, no session id. Resolves at delivery to whichever "
            "seat covers your item's scope, and parks for the next seat when "
            "none is live."
        ),
    )
    parser.add_argument(
        "--steering-scope",
        dest="steering_scope",
        type=steering_scope_argument,
        default=None,
        metavar="JSON",
        help=(
            "ANCHOR (union). The steering scope to address when you hold no "
            "item, as JSON: '{\"project_id\": N}'. Implies --steering."
        ),
    )


def selector_payload(parsed: argparse.Namespace) -> dict[str, Any]:
    selector = {
        dest: list(getattr(parsed, dest))
        for dest, _flag in SELECTOR_ARGUMENTS
        if getattr(parsed, dest)
    }
    if parsed.universe:
        selector["universe"] = True
    if getattr(parsed, "steering", False):
        selector["steering"] = True
    raw_scope = getattr(parsed, "steering_scope", None)
    if raw_scope:
        selector["steering_scope"] = raw_scope
    return selector


def add_message_delivery_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--idempotency-key",
        metavar="K",
        help="Reuse a caller-generated key to avoid duplicate sends.",
    )
    parser.add_argument(
        "--confirmation-token", metavar="T", help="Exact preview token."
    )


def read_stdin_payload(parsed: argparse.Namespace) -> str | None:
    """Read sensitive text only from stdin, never from the process arguments."""
    if not parsed.stdin:
        return None
    value = read_stdin_text()
    return value if value.strip() else None


def write_message_result(response: Any, stdout: TextIO, stderr: TextIO) -> None:
    del stderr
    if getattr(response, "function", "") == "session_control.message.acknowledge":
        result = response.result or {}
        message = result.get("message") or {}
        message_id = result.get("message_id") or message.get("message_id")
        state = result.get("state") or message.get("state") or "acknowledged"
        print(f"msg {message_id} acknowledged (state {state})", file=stdout)
        return
    from yoke_cli.transport.output_limit import full_output_requested

    result = response.result or {}
    if full_output_requested() and result.get("messages"):
        for message in result["messages"]:
            write_human_message_result({"message": message}, stdout, with_body=True)
        return
    write_human_message_result(result, stdout)


def write_message_detail_result(response: Any, stdout: TextIO, stderr: TextIO) -> None:
    """The authorized read of one message, where the body is the answer."""
    del stderr
    from yoke_cli.transport.output_limit import (
        full_output_requested,
        registered_read_requested,
    )
    from yoke_contracts.read_detail import excerpt

    result = response.result or {}
    if full_output_requested() or not registered_read_requested():
        write_human_message_result(result, stdout, with_body=True)
        return
    message = result.get("message") or {}
    # A short letter is already the routine answer; only long prose needs a preview.
    if len(str(message.get("body") or "").encode("utf-8")) <= 2_000:
        write_human_message_result(result, stdout, with_body=True)
        return
    print(
        f"Message: {message.get('message_id')}; state: {message.get('state')}",
        file=stdout,
    )
    print(
        f"Sender: {message.get('sender_session_id') or message.get('sender_actor_label')}",
        file=stdout,
    )
    print(f"Body preview: {excerpt(message.get('body'))}", file=stdout)
    print(
        f"Read the complete body before acting: yoke messages get {message.get('message_id')} body",
        file=stdout,
    )
    if message.get("acknowledgement_command"):
        print(message["acknowledgement_command"], file=stdout)


def write_launch_result(response: Any, stdout: TextIO, stderr: TextIO) -> None:
    del stderr
    write_human_launch_result(response.result or {}, stdout)


__all__ = [
    "add_message_delivery_arguments",
    "STEERING_SCOPE_EXAMPLE",
    "SELECTOR_HELP",
    "SELECTOR_SYNOPSIS",
    "add_selector_arguments",
    "read_stdin_payload",
    "selector_payload",
    "steering_scope_argument",
    "write_launch_result",
    "write_message_detail_result",
    "write_message_result",
]
