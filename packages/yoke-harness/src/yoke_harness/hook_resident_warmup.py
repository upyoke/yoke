"""Load what a session's first turn needs before a new resident answers.

A resident starts when the first hook of a session finds none running, which
on a fresh machine is exactly the session-start and first-prompt hooks that
carry the startup orientation. Left to the requests, those two hooks each
imported their policy chain, the orientation composer and, on a local
universe, the whole handler registry, while their own budgets ran. Measured
on native Windows, a warm resident answered them in under 2 s, a cold one in
5-9 s, and the first prompt missed its budget and lost the orientation.

The resident loads them once here, before it answers anything. Callers that
connect meanwhile queue on the listening socket, so a prompt that arrives
seconds after session start waits for one warm-up instead of repeating it.

A load that fails here is reported on stderr, which is the resident log,
and left for the request that needs it: that request names the failure and
its recovery where the affected agent reads it, so warm-up never stops the
resident or turns a recoverable refusal into an unanswered hook.
"""

from __future__ import annotations

import importlib
import sys

from yoke_contracts.hook_runner.chain_registry import (
    SESSION_ORIENTATION_EVENT,
    SESSION_START_EVENT,
    chain_for,
)

_FIRST_TURN_EVENTS = (SESSION_START_EVENT, SESSION_ORIENTATION_EVENT)
_FIRST_TURN_MODULES = (
    "yoke_core.hooks.local_entry",
    "yoke_core.domain.session_orientation",
    "yoke_cli.config.setup_facts_summary",
)


def first_turn_modules() -> tuple[str, ...]:
    """The modules the first SessionStart and prompt evaluations import."""
    chained = [
        module_id for event in _FIRST_TURN_EVENTS for module_id in chain_for(event)
    ]
    return tuple(dict.fromkeys([*_FIRST_TURN_MODULES, *chained]))


def preload_first_turn() -> None:
    """Import the first turn's modules and, on a local universe, its handlers."""
    for module_id in first_turn_modules():
        try:
            importlib.import_module(module_id)
        except Exception as exc:  # noqa: BLE001 — the request reports it
            _report(f"import {module_id}", exc)
    try:
        from yoke_cli.commands.local_dispatch_preload import ensure_handlers_loaded

        ensure_handlers_loaded()
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — the request reports it
        _report("load the handler registry", exc)


def _report(step: str, exc: BaseException) -> None:
    sys.stderr.write(
        f"yoke hook resident: warm-up could not {step} "
        f"({type(exc).__name__}: {exc}); the first hook that needs it will "
        "name the failure and its recovery.\n"
    )


__all__ = ["first_turn_modules", "preload_first_turn"]
