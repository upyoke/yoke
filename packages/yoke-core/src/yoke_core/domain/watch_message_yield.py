"""End an in-turn watch early so waiting Fleet messages can be delivered.

Harness hooks deliver messages between tool calls, so a watch that holds
its turn open also holds back every message sent to it. The wrappers that
opt in wait only on work that survives them and can be resumed:

- *Runner-side* yields stop a child that only polls remote state. The pulse
  reports the waiting messages and the runner reaps the child, but only
  while the wrapper says its child is in that polling phase.
- *Engine-side* yields never interrupt the child. The child reads
  :data:`MESSAGE_YIELD_ENV`, stops itself at a safe boundary and prints a
  :data:`MESSAGE_PENDING_STATE` result carrying its own resume arguments.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Sequence

from yoke_contracts.timestamps import format_instant, utc_now
from yoke_core.domain import process_group_reaping

#: Internal runner-to-engine contract, not a setting: the watch start instant.
MESSAGE_YIELD_ENV = "YOKE_WATCH_MESSAGE_YIELD"
MESSAGE_PENDING_STATE = "message_pending"
#: How long a quiet child may keep the runner from checking its pulse clock.
PULSE_CHECK_SECONDS = 5.0


class MessageYield:
    """One in-turn watch's permission to yield, and what it has seen so far."""

    def __init__(
        self,
        *,
        args: Sequence[str],
        resume_command: Callable[[Sequence[str]], str],
        ready: bool = False,
        readiness: Callable[[str], bool | None] | None = None,
        engine_side: bool = False,
    ) -> None:
        """Start a watch's yield state at the current instant.

        *readiness* reads each child line and answers True or False when the
        line enters or leaves the interruptible phase, and None otherwise.
        """
        self.since = format_instant(utc_now())
        self.yielded = False
        self._args = list(args)
        self._resume_command = resume_command
        self._ready = ready
        self._readiness = readiness
        self._engine_side = engine_side
        self._count = 0

    def child_environment(self, env: Mapping[str, str]) -> dict[str, str]:
        """Tell an engine that yields for itself when this watch started.

        Other children never read it, and a command one of them runs must
        not inherit it.
        """
        return {**env, MESSAGE_YIELD_ENV: self.since} if self._engine_side else {**env}

    def pulse_payload(self) -> dict[str, str]:
        return {} if self._engine_side else {"messages_since": self.since}

    def note_pulse(self, result: Mapping[str, Any]) -> None:
        self._count = int(result.get("deliverable_messages") or 0)

    def reap_if_due(self, proc: Any, lines: Sequence[str]) -> bool:
        """Reap a live child that is ready to yield to waiting messages."""
        for line in lines:
            phase = self._readiness(line) if self._readiness else None
            if phase is not None:
                self._ready = phase
        if not self._ready or self._count < 1 or proc.poll() is not None:
            return False
        process_group_reaping.terminate_process_group(proc)
        self.yielded = True
        return True

    def notice(self, kind: str, last_summary: str | None) -> str | None:
        """The line that names the waiting messages and the resume command."""
        count, args = self._count, self._args
        if not self.yielded:
            try:
                result = json.loads(last_summary or "")
            except ValueError:
                return None
            if (
                not isinstance(result, dict)
                or result.get("state") != MESSAGE_PENDING_STATE
            ):
                return None
            count, args = result["deliverable_messages"], result["resume_args"]
        return (
            f"# watch_{kind} message_pending: {count} Fleet message(s) wait for "
            f"this session; resume with: {self._resume_command(args)}\n"
        )


__all__ = [
    "MESSAGE_PENDING_STATE",
    "MESSAGE_YIELD_ENV",
    "PULSE_CHECK_SECONDS",
    "MessageYield",
]
