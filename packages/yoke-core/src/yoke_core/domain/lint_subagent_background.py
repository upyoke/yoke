"""PreToolUse hook: deny background work and timers a turn cannot own.

Yoke subagents (the engineer/tester/architect/boss/simulator agents
dispatched via the Claude ``Agent`` tool) run as *atomic turns*: the
harness fires ``SubagentStop`` at end-of-turn, and any ``Monitor`` wake
that fires after the turn ends has nowhere to deliver. The result is a
deadlock — the subagent suspends mid-flight and the parent dispatch
waits for a wake the orchestrator was never told to send. Operationally
this also leaves orphan watcher subprocesses around ``yoke.db``.

This lint blocks the unsafe shapes in subagent context:

- ``Bash(run_in_background=true)`` — the long-command background pattern.
- ``Monitor`` — wake-as-turn primitive the subagent cannot drive.
- ``ScheduleWakeup`` / ``TaskOutput`` — same wake-loss concern.
- Watcher wrappers (``watch_pytest``, ``watch_merge``, ``watch_doctor``,
  ``watch_tail``) when explicitly backgrounded.

A main session may use every one of these surfaces, with one exception. In
a relay-launched or relay-resumed headless session, ``ScheduleWakeup`` keeps
the native process alive until its timer fires, and Yoke holds every message
wake while that process lives. The client reports that scope as a fact
(:func:`yoke_contracts.hook_runner.client_facts.headless_launch`); the deny
points to ``yoke sessions wake schedule``. A ``stop`` call arms no timer and
stays allowed. The canonical long-command shape for main sessions is the
``Bash(run_in_background=true)`` + ``Monitor`` pair documented in
``docs/public/agents/claude.md`` ("Long commands and waits").

Subagent context detection
--------------------------

A ``(parent session_id, CLAUDE_PROJECT_DIR)`` heuristic fails for every
real-world subagent dispatch, because subagents inherit the parent's
``CLAUDE_PROJECT_DIR``. Detection relies instead on a structural signal
authored by the subagent's own hook configuration, not on payload
guesswork.

The structural signals (in order):

1. ``--agent-type <name>`` CLI flag passed by the subagent's hook
   command line.
2. ``YOKE_HOOK_AGENT_TYPE`` environment variable.
3. ``agent_type`` field on the PreToolUse payload (forward-compat for
   future Claude SDK releases that surface one).

When no signal is present the session is a main session, and only the
headless ``ScheduleWakeup`` rule above applies. Live subagent dispatches reach
the deny path: each Bash-capable subagent's rendered adapter exports
``YOKE_HOOK_AGENT_TYPE=<role>`` on its hook command lines (composed by
``yoke_core.domain.agents_render_subagent_hooks``).

On a hit the guard always returns a blocking deny; the hook runner's mode
gate applies ``.yoke/lint-config`` key ``lint_subagent_background``
(registry default ``deny``) and downgrades to a ``warn`` row in warn mode.

Suppression: ``# lint:no-subagent-background-check`` on the Bash command
body or in the ``reason`` of a ``ScheduleWakeup`` payload. The token is
recorded as audit evidence (``outcome=suppression_attempted``) but does
NOT unblock the rule.
"""

from __future__ import annotations

import argparse
import json

from yoke_core.hooks.decision_render import render_codex_decision
import re
import sys
from typing import Optional

from yoke_contracts.hook_runner.client_facts import headless_launch
from yoke_contracts.hook_runner.denial_identity import attach_check_id
from yoke_core.domain.lint_subagent_background_constants import (
    AGENT_TYPE_ENV_VAR,
    SUPPRESSION_TOKEN,
    WAKE_LOSS_TOOLS,
    WATCHER_MODULE_NAMES,
)
from yoke_core.domain.lint_subagent_background_decide import (
    format_headless_timer_reason,
    format_reason,
)
from yoke_core.hooks.types import (
    HookContext,
    HookDecision,
    Next,
    Outcome,
)
from yoke_core.domain.lint_command_extract import extract_command as _extract_command

# Strips fd-duplication patterns (`2>&1`, `>&2`, `<&3`, etc.) and the `&&`
# logical-AND operator so the residual `&` is the real backgrounding token.
_FD_DUP_PATTERN = re.compile(r"\d*[<>]>?&\d+")


def _has_real_backgrounding_amp(command: str) -> bool:
    """True when ``&`` appears as a backgrounding operator (not ``2>&1`` / ``&&``)."""
    if not command or "&" not in command:
        return False
    stripped = _FD_DUP_PATTERN.sub("", command).replace("&&", "")
    return "&" in stripped


# Re-export public constants so callers can import them from this module
# regardless of which sibling defined them (matches polling-lint pattern).
__all__ = [
    "AGENT_TYPE_ENV_VAR",
    "SUPPRESSION_TOKEN",
    "evaluate",
    "evaluate_payload",
    "main",
]


def _agent_type_from_payload(payload: dict) -> Optional[str]:
    value = payload.get("agent_type") if isinstance(payload, dict) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _detect_agent_type(payload: dict, cli_agent_type: Optional[str]) -> Optional[str]:
    # Every evaluation path carries the harness's agent type in the payload
    # (relay and local entry both lift YOKE_HOOK_AGENT_TYPE into it).
    if cli_agent_type and cli_agent_type.strip():
        return cli_agent_type.strip()
    return _agent_type_from_payload(payload)


def _extract_run_in_background(payload: dict) -> bool:
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        value = tool_input.get("run_in_background")
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ("true", "1", "yes")
    return False


def _command_invokes_watcher(command: str) -> Optional[str]:
    if not command:
        return None
    for name in WATCHER_MODULE_NAMES:
        if name in command:
            return name
    return None


def _has_suppression(payload: dict) -> bool:
    command = _extract_command(payload)
    if SUPPRESSION_TOKEN in command:
        return True
    tool_input = payload.get("tool_input")
    if isinstance(tool_input, dict):
        reason = tool_input.get("reason")
        if isinstance(reason, str) and SUPPRESSION_TOKEN in reason:
            return True
    return False


def _arms_headless_timer(payload: dict, tool_name: str) -> bool:
    """True when a headless main session would hold its process on a timer."""
    if tool_name != "ScheduleWakeup" or not headless_launch(payload):
        return False
    tool_input = payload.get("tool_input")
    return not (isinstance(tool_input, dict) and tool_input.get("stop") is True)


def evaluate_payload(
    payload: dict,
    *,
    agent_type: Optional[str] = None,
    tool_name: Optional[str] = None,
) -> Optional[tuple[str, str, str]]:
    """Return ``(reason, tool_name, outcome)`` when the rule fires.

    *tool_name* is the runner's tool name; ``None`` reads the payload's
    ``tool_name``. Returns ``None`` when neither the subagent rules nor the
    headless timer rule applies.
    """
    if not isinstance(payload, dict):
        return None
    if tool_name is None:
        raw_tool = payload.get("tool_name")
        tool_name = raw_tool if isinstance(raw_tool, str) else ""
    if not _detect_agent_type(payload, agent_type):
        if not _arms_headless_timer(payload, tool_name):
            return None
        suppressed = _has_suppression(payload)
        return (
            attach_check_id(
                format_headless_timer_reason(suppressed=suppressed),
                check_id="lint-subagent-background",
            ),
            tool_name,
            "suppression_attempted" if suppressed else "denied",
        )

    command = _extract_command(payload)
    run_in_background = _extract_run_in_background(payload)
    watcher = _command_invokes_watcher(command) if tool_name == "Bash" else None
    suppressed = _has_suppression(payload)

    fires = False
    if tool_name in WAKE_LOSS_TOOLS:
        fires = True
    elif tool_name == "Bash":
        if run_in_background:
            fires = True
        elif watcher and (_has_real_backgrounding_amp(command) or "nohup" in command):
            # Foreground watcher wrapper calls are the canonical subagent
            # shape — only deny when the command is explicitly backgrounded.
            fires = True
    if not fires:
        return None

    outcome = "suppression_attempted" if suppressed else "denied"
    reason = attach_check_id(
        format_reason(
            tool_name=tool_name,
            command=command,
            watcher=watcher,
            run_in_background=run_in_background,
            suppressed=suppressed,
        ),
        check_id="lint-subagent-background",
    )
    return reason, tool_name, outcome


def _allow_decision() -> HookDecision:
    return HookDecision(outcome=Outcome.NOOP, next=Next.CONTINUE)


def evaluate(record: HookContext) -> HookDecision:
    """Run the lint against a typed :class:`HookContext`."""
    payload = record.payload if isinstance(record.payload, dict) else {}
    verdict = evaluate_payload(payload, tool_name=record.tool_name or "")
    if verdict is None:
        return _allow_decision()
    reason, tool_name, outcome = verdict
    return HookDecision(
        outcome=Outcome.DENY,
        message=reason,
        audit_fields={
            "reason": reason,
            "tool_name": tool_name,
            "audit_outcome": outcome,
        },
        block=True,
        next=Next.STOP,
    )


def main() -> int:
    """CLI entry: read stdin, evaluate, print deny envelope on deny.

    Accepts ``--agent-type <name>`` so subagent hook configurations can
    explicitly assert the subagent context the lint should treat them
    under (mirrors the ``observe`` pattern).
    """
    parser = argparse.ArgumentParser(
        prog="python3 -m yoke_core.domain.lint_subagent_background",
        description=(
            "PreToolUse lint. Denies background watcher and "
            "wake-loss-prone surfaces inside a Yoke subagent's hook "
            "chain, and ScheduleWakeup in a relay-launched headless "
            "session. Allows everything else."
        ),
    )
    parser.add_argument(
        "--agent-type",
        default=None,
        help=(
            "Subagent role name. Sets subagent context explicitly when "
            "the payload-side signal is unavailable."
        ),
    )
    args, _unused = parser.parse_known_args()

    try:
        stdin_data = sys.stdin.read() or ""
    except Exception:
        return 0
    try:
        payload = json.loads(stdin_data)
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0

    verdict = evaluate_payload(payload, agent_type=args.agent_type)
    if verdict is None:
        return 0
    reason, _tool_name, _outcome = verdict
    print(
        render_codex_decision(
            [HookDecision(Outcome.DENY, message=reason, block=True)], "PreToolUse"
        )[0]
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
