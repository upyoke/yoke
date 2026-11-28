"""The machine-wide event set equals each harness's project hook set.

Yoke installs its hooks once per machine, so a lane or a checkout without
project hook files runs the same chains a project config would. The project
renders are the reference: every ``(native event, matcher, verb)`` they wire
the user config wires too, and nothing else. A chain added to a project
render fails this test until the contract installs it machine-wide.
"""

from __future__ import annotations

import re

import pytest

from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.hook_runner.guard_scope import GuardScope, guard_scope
from yoke_contracts.hook_runner.hook_ordering import HOOK_ORDERING
from yoke_contracts.machine_hooks_render import render_user_hook_entries
from yoke_core.domain.agents_render_hooks import (
    render_claude_hooks_block,
    render_codex_hooks_block,
    render_cursor_hooks_block,
)

_VERB = re.compile(r"yoke hook evaluate (\w+)")


def _wired(block: dict) -> set[tuple[str, str | None, str]]:
    wired = set()
    for native, entries in block.items():
        for entry in entries:
            for handler in entry.get("hooks", [entry]):
                verb = _VERB.search(handler["command"])
                assert verb, handler
                wired.add((native, entry.get("matcher"), verb.group(1)))
    return wired


_PROJECT_BLOCKS = {
    "claude-code": render_claude_hooks_block,
    "codex": render_codex_hooks_block,
    "cursor": lambda: render_cursor_hooks_block()["hooks"],
}


@pytest.mark.parametrize("harness_id", sorted(HARNESS_MACHINE_HOOKS))
def test_machine_set_equals_project_set(harness_id):
    machine = _wired(render_user_hook_entries(HARNESS_MACHINE_HOOKS[harness_id]))
    assert machine == _wired(_PROJECT_BLOCKS[harness_id]())


@pytest.mark.parametrize("harness_id", sorted(HARNESS_MACHINE_HOOKS))
def test_every_machine_guard_chain_is_installed(harness_id):
    spec = HARNESS_MACHINE_HOOKS[harness_id]
    pairs = {
        (event, matcher)
        for event, chains in HOOK_ORDERING.items()
        for matcher, chain in chains.items()
        if any(guard_scope(module) is GuardScope.MACHINE for module in chain)
    }
    assert pairs, "no machine guard is registered in any hook chain"
    for verb, matcher in pairs:
        events = [event for event in spec.events if event.verb == verb]
        assert events, f"{harness_id} installs no {verb} hook for machine guards"
        assert any(
            event.matcher is None or matcher in event.matcher.split("|")
            for event in events
        )


@pytest.mark.parametrize("harness_id", sorted(HARNESS_MACHINE_HOOKS))
def test_session_start_accepts_every_source(harness_id):
    events = [
        e for e in HARNESS_MACHINE_HOOKS[harness_id].events if e.verb == "SessionStart"
    ]
    assert events
    assert all(e.matcher is None for e in events)
