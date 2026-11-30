"""Yield a plan run to waiting Fleet messages between two cases.

A case is never interrupted. Once this invocation has recorded a case, the
check-in before the next one also counts waiting messages. If there are any,
the walk records the same safe pause a lost check-in records, so the
execution keeps its host and cursor and resumes without repeating a case.
"""

from __future__ import annotations

import os
import sys
from argparse import Namespace
from typing import Any, Mapping
from uuid import uuid4

from yoke_core.domain.qa_plan_execution_checkin import communication_unknown
from yoke_core.domain.qa_plan_execution_result_state import QaPlanExecutionError
from yoke_core.domain.watch_message_yield import (
    MESSAGE_PENDING_STATE,
    MESSAGE_YIELD_ENV,
)


def take_yield_instant(execution: Mapping[str, Any]) -> str:
    """Take the watch's yield instant, or "" when this walk must not yield.

    Taking it keeps it from the commands the cases run. An older server
    refuses a check-in that asks for the count, so it is never asked.
    """
    since = os.environ.pop(MESSAGE_YIELD_ENV, "")
    return since if execution.get("checkin_counts_messages") is True else ""


def pause_for_messages(
    count, *, call, execution, target, actor, cursor, results
) -> dict[str, Any] | None:
    """Pause before the case at *cursor*; None means run that case instead.

    A refused pause changed nothing, so the walk goes on. An unanswered one
    may have landed, so it raises into the walk's communication recovery.
    """
    execution_id = str(execution["execution_id"])
    try:
        call(
            function_id="qa.plan_execution.pause",
            target=target,
            payload={
                "execution_id": execution_id,
                "phase": "checkin",
                "cursor": cursor,
                "request_id": str(uuid4()),
                "attempts": [],
            },
            actor=actor,
        )
    except QaPlanExecutionError as exc:
        if communication_unknown(exc):
            raise
        print(
            f"# qa plan run: {count} Fleet message(s) wait, but the pause was "
            f"refused, so the next case runs first: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return None
    return {
        "execution_id": execution_id,
        "state": MESSAGE_PENDING_STATE,
        "deliverable_messages": count,
        "cursor_ordinal": cursor,
        "results": results,
        "executed_count": len(results),
    }


def resume_arguments(parsed: Namespace, execution_id: str) -> list[str]:
    """Rebuild this run's arguments to re-enter *execution_id*.

    The execution already fixes its partition, deployment run, host,
    replacements and recovery state, and resume refuses most of them. A run
    with no item also drops its stage, which resume would read as a
    standalone plan's.
    """
    kept = ["item", "transition", "stage"] if parsed.item else []
    kept += ["plan", "project", "base_url", "expected_branch", "expected_sha"]
    kept += ["timeout_seconds", "checkout_path", "session_id"]
    args: list[str] = []
    for name in kept:
        value = getattr(parsed, name)
        if value not in (None, ""):
            args += [f"--{name.replace('_', '-')}", str(value)]
    if parsed.allow_tree_mismatch:
        args.append("--allow-tree-mismatch")
    return [*args, "--resume-execution-id", execution_id]


__all__ = ["pause_for_messages", "resume_arguments", "take_yield_instant"]
