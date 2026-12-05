"""The one reader for text or bytes a CLI command takes on stdin.

Input that was meant for a command arrives as a pipe (``printf ... |``), a
heredoc or a redirected file, and those are read to end of input with no
deadline, however late the producer's first byte comes. Two sources can
never end and are refused at once instead of blocking:

- a terminal, where nothing is being typed for a command run by an agent;
- a socket inside an agent session. A harness hands its shell a stdio socket
  that stays open for the whole session (Claude Code on macOS and Linux), and
  zsh runs a heredoc body's command substitutions with that fd 0, so a
  ``yoke ... --stdin`` named in an unquoted heredoc body would wait forever.

A socket outside an agent session still reads: ssh and test-machine exec
give a remote command a socketpair stdin. On Windows the harness's stdio is a
named pipe, which the reader cannot tell from an intended pipe, so only the
heredoc shell check guards that case there.
"""

from __future__ import annotations

import os
import stat
import sys

from yoke_contracts.refusal_recovery import compose_refusal


class StdinUnavailable(ValueError):
    """Stdin can never deliver input, so reading it would block forever."""


_RECOVERY = (
    "Pipe the input in (printf '%s' \"$text\" | yoke ...) or redirect a file "
    "(yoke ... < note.txt)"
)


def _in_agent_session() -> bool:
    """A harness stamped its own session id here, or a harness is an ancestor.

    ``YOKE_SESSION_ID`` does not count: it is an operator override any shell
    may export. Cursor stamps no id, so its sessions show through ancestry.
    """
    # Imported here: the process-table walk is needed only for a socket.
    from yoke_contracts.harness_family_identity import (
        SESSION_ID_ENV_FAMILIES,
        family_env_session_id,
        nearest_harness_family,
    )

    return (
        any(family_env_session_id(family) for family in SESSION_ID_ENV_FAMILIES)
        or nearest_harness_family() is not None
    )


def _refusal(source: str) -> str | None:
    try:
        descriptor = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        return None  # Not an OS stream (a test double or a closed stdin).
    try:
        if os.isatty(descriptor):
            return f"stdin_is_terminal: {source} must be piped in, and stdin is a terminal"
        mode = os.fstat(descriptor).st_mode
    except OSError:
        return None
    if stat.S_ISSOCK(mode) and _in_agent_session():
        return (
            f"stdin_is_harness_stream: {source} must be piped in, and stdin is "
            "the agent harness's own stream, which never ends"
        )
    return None


def _check(source: str) -> None:
    reason = _refusal(source)
    if reason is not None:
        raise StdinUnavailable(compose_refusal(reason, recovery=_RECOVERY))


def read_stdin_text(source: str = "--stdin") -> str:
    """Return all of stdin as text, or refuse a source that never ends.

    ``source`` names what the caller reads, as the refusal shows it: the
    flag (``--token-stdin``) or the value (``the token``).
    """
    _check(source)
    return sys.stdin.read()


def read_stdin_bytes(source: str = "--stdin") -> bytes:
    """Return all of stdin as bytes, or refuse a source that never ends."""
    _check(source)
    return sys.stdin.buffer.read()


__all__ = ["StdinUnavailable", "read_stdin_bytes", "read_stdin_text"]
