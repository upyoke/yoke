"""PreToolUse Bash lint: refuse text the shell would substitute unasked.

Two shapes are findings: a ``yoke`` argument whose double quotes carry
backticks or ``$(``, and any heredoc whose delimiter is unquoted and whose
body carries them. The shell runs those substitutions before the command
starts, so prose that names a command runs it; a substituted command that
reads stdin then blocks on the harness's never-closing stream. A quoted
delimiter (``<<'E'``) keeps the body literal and passes, as does a body that
expands only ``$VAR``.
"""

from __future__ import annotations

from yoke_core.hooks.decision_render import render_codex_decision

import json
import re
import sys
from typing import Optional, Tuple

from yoke_contracts.hook_runner import shell_expansion_scan
from yoke_contracts.hook_runner.shell_statements import pipeline_spans
from yoke_core.domain.lint_shell_backtick_search import _extract_command
from yoke_core.domain.lint_yoke_quoted_shell_substitution_messages import (
    SUPPRESSION_TOKEN,
    format_reason,
)
from yoke_core.hooks.types import HookContext, HookDecision, Next, Outcome

# Command token is exactly ``yoke`` (optional path prefix), not ``yoke-cli``.
_YOKE_CMD_RE = re.compile(
    r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*(?:\S*/)?yoke(?=\s|$)"
)


def _substitution_finding(command: str) -> Optional[Tuple[str, str]]:
    """Find the first text the shell would substitute before a command runs.

    Returns the finding kind -- ``"argument"`` for a double-quoted ``yoke``
    argument, ``"heredoc"`` for any heredoc the shell expands -- beside the
    offending text. A quoted heredoc delimiter makes its whole body literal,
    so that body is never a finding; that is what keeps the refusal's own
    recovery usable.
    """
    scanned = shell_expansion_scan.scan(command)
    for group in pipeline_spans(scanned.code, split_background=True):
        for _start, segment in group:
            if _YOKE_CMD_RE.match(segment) is None:
                continue
            for span in shell_expansion_scan.double_quoted_spans(segment):
                if shell_expansion_scan.has_substitution(span):
                    return "argument", span
    for heredoc in scanned.heredocs:
        if heredoc.expands and shell_expansion_scan.has_substitution(heredoc.body):
            return "heredoc", heredoc.body
    return None


def evaluate_payload(payload: dict) -> Optional[Tuple[str, str]]:
    """Return ``(reason, audit_outcome)`` for substituted text, else None."""
    if not isinstance(payload, dict):
        return None
    command = _extract_command(payload)
    if not command:
        return None
    finding = _substitution_finding(command)
    if finding is None:
        return None
    kind, text = finding
    suppression_seen = SUPPRESSION_TOKEN in command
    reason = format_reason(kind, text, suppression_seen, command=command)
    return reason, "suppression_attempted" if suppression_seen else "denied"


def evaluate(record: HookContext) -> HookDecision:
    if record.tool_name and record.tool_name != "Bash":
        return HookDecision(outcome=Outcome.NOOP, next=Next.CONTINUE)
    payload = record.payload if isinstance(record.payload, dict) else {}
    verdict = evaluate_payload(payload)
    if verdict is None:
        return HookDecision(outcome=Outcome.NOOP, next=Next.CONTINUE)
    reason, outcome = verdict
    return HookDecision(
        outcome=Outcome.DENY,
        message=reason,
        audit_fields={"reason": reason, "audit_outcome": outcome},
        block=True,
        next=Next.STOP,
    )


def _build_context_from_payload(payload: dict) -> HookContext:
    cwd = payload.get("cwd")
    session_id = payload.get("session_id")
    tool_name = payload.get("tool_name")
    return HookContext(
        event_name="PreToolUse",
        executor_family="claude",
        executor_surface="claude",
        payload=payload,
        tool_name=tool_name if isinstance(tool_name, str) and tool_name else None,
        command_body=_extract_command(payload) or None,
        cwd=cwd if isinstance(cwd, str) else None,
        session_id=session_id if isinstance(session_id, str) else None,
    )


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "")
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0
    decision = evaluate(_build_context_from_payload(payload))
    if decision.outcome is Outcome.DENY and decision.message:
        print(render_codex_decision([decision], "PreToolUse")[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
