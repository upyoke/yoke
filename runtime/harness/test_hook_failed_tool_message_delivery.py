"""A failed tool call's own hook delivers the messages that ended it.

A watch that yields to waiting messages exits non-zero (75), so its call
ends as a failed tool call. Claude Code reports that call on
PostToolUseFailure, not PostToolUse, so the message must be injected there
or it waits for a later call. Codex reports every finished Bash call on
PostToolUse. Cursor records no context channel on postToolUseFailure, so
there the hook leases nothing.
"""

from __future__ import annotations

import json

import pytest

from yoke_contracts.session_control.capabilities import (
    SESSION_SURFACE_CAPABILITIES,
    capability_for_surface,
)
from yoke_core.hooks import session_message_delivery as delivery
from yoke_core.hooks.decision_render import render_claude_decision
from yoke_core.hooks.types import Outcome
from runtime.harness.session_message_delivery_test_helpers import (
    FakePort,
    hook_context as _context,
)

CLAUDE_SURFACES = sorted(
    surface for surface in SESSION_SURFACE_CAPABILITIES if surface.startswith("claude-")
)


@pytest.mark.parametrize("surface", CLAUDE_SURFACES)
def test_claude_failed_call_hook_injects_the_waiting_message(
    monkeypatch: pytest.MonkeyPatch, surface: str
) -> None:
    port = FakePort()
    monkeypatch.setattr(delivery, "_delivery_port", lambda: port)

    decision = delivery.evaluate(
        _context("PostToolUseFailure", family="claude", surface=surface)
    )

    assert port.leased == [("session-top", "PostToolUseFailure", 10)]
    rendered, exit_code = render_claude_decision([decision], "PostToolUseFailure")
    assert exit_code == 0
    envelope = json.loads(rendered)["hookSpecificOutput"]
    assert envelope["hookEventName"] == "PostToolUseFailure"
    assert "YOKE_SESSION_MESSAGE_LEASE:lease-1" in envelope["additionalContext"]


def test_cursor_failed_call_hook_leases_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    port = FakePort()
    monkeypatch.setattr(delivery, "_delivery_port", lambda: port)

    decision = delivery.evaluate(
        _context("PostToolUseFailure", family="cursor", surface="cursor-cli")
    )

    assert decision.outcome is Outcome.NOOP
    assert port.leased == []


@pytest.mark.parametrize("surface", sorted(SESSION_SURFACE_CAPABILITIES))
def test_each_surface_names_the_event_a_failed_call_fires(surface: str) -> None:
    capability = capability_for_surface(surface)
    assert capability is not None
    expected = "PostToolUse" if surface.startswith("codex-") else "PostToolUseFailure"
    assert capability.failed_tool_event == expected
    injects = capability.failed_tool_event in capability.inject_events
    assert injects is not surface.startswith("cursor-")
