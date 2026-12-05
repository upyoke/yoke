"""Deadlines for tests that stand in for the hook client."""

from __future__ import annotations

import time

from yoke_contracts.hook_budget import hook_deadline
from yoke_core.domain import session_orientation


def fresh_deadline() -> float:
    """The deadline of a hook process that starts now with the default budget."""
    return hook_deadline({}, time.monotonic())


def orient(event_name: str, stdin_data: str, *, cursor: bool = False) -> str | None:
    """Compose orientation as a hook that still has its whole budget."""
    return session_orientation.orientation_for_hook(
        event_name, stdin_data, deadline_monotonic=fresh_deadline(), cursor=cursor
    )
