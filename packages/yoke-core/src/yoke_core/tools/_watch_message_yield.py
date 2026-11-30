"""Give a wrapper its message yield when this caller waits in its own turn."""

from __future__ import annotations

from typing import Callable, Sequence

from yoke_core.domain.watch_message_yield import MessageYield
from yoke_core.tools._watch_foreground_command import resume_command
from yoke_core.tools._watch_wait_mode import resolve_wait_mode


def in_turn_message_yield(
    *,
    kind: str,
    wrapper_module: str,
    wrapper_args: Sequence[str],
    wrapper_options: Sequence[str] = (),
    ready: bool = False,
    readiness: Callable[[str], bool | None] | None = None,
    engine_side: bool = False,
) -> MessageYield | None:
    """Return the yield, or None when a background wake delivers messages."""
    if not resolve_wait_mode().waits_in_turn:
        return None
    return MessageYield(
        args=wrapper_args,
        resume_command=lambda args: resume_command(
            kind=kind,
            wrapper_module=wrapper_module,
            wrapper_args=args,
            wrapper_options=wrapper_options,
        ),
        ready=ready,
        readiness=readiness,
        engine_side=engine_side,
    )


__all__ = ["in_turn_message_yield"]
