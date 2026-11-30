"""Delivery-confirmed startup-orientation state for one harness session.

Orientation is composed in one short-lived hook request and printed for the
harness to read. Between those two moments the block can still be lost: a
deny replaces the allow stdout it was merged into, a hook the harness kills
on its own timeout never prints anything, and the resident can finish after
its client stopped listening. The session that
misses it never gets a second startup, so recording "composed" as if it
were "delivered" turns one bad moment into a whole session with no bearings
— the shape a live Cursor session hit during a relay-turbulence window.

This module keeps the facts apart. A request *claims* the attempt before it
composes; *delivery* is confirmed only by a request that returned an allow
before its deadline, and a request that finished in time without delivering
*settles* its attempt as lost. A claim another request still holds keeps
sibling hooks silent: Cursor runs parallel tool calls' postToolUse hooks at
once, and without the claim each of them re-delivered the block. A lost or
abandoned attempt lets the next context-bearing event re-deliver the block.

The deadline is the hook client's own, when it stops listening. The claim
ends there, and from then on its request can neither confirm nor settle, so
a late evaluation never retires the block or touches a newer claim.

The delivered marker proves that Yoke produced the block before that
deadline, not that the harness or the agent received it. A reply lost just
before the deadline, or after the client read it, is still recorded as
delivered and is not sent again until the context resets.

Every fact is a filesystem marker, decided under one per-session file lock,
because hook events run in separate processes and resident threads. The
request-scoped handle exists only so confirming and settling callers do not
re-derive a session id they never parsed.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import sys
import time

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from filelock import FileLock, Timeout

from yoke_contracts.hook_budget import harness_budget_ceiling_ms
from yoke_contracts.hook_runner.chain_registry import (
    PRE_COMPACT_EVENT,
    SESSION_START_EVENT,
)


__all__ = [
    "claim_orientation_attempt",
    "confirm_orientation_delivery",
    "orientation_delivered",
    "reset_orientation_delivery",
    "resets_orientation",
    "settle_orientation_attempt",
]

# SessionStart sources (Claude, Codex) that start over with a fresh context
# window inside the same session.
_CONTEXT_RESET_SOURCES = frozenset({"clear", "compact"})

# No deadline is further off than the largest budget. One that is comes from
# before a reboot restarted the monotonic clock, so its claim is over.
_LONGEST_CLAIM_SECONDS = harness_budget_ceiling_ms() / 1000
_LOCK_TIMEOUT_SECONDS = 2.0
_COMPOSING = "composing"
_LOST = "lost"


@dataclass(frozen=True)
class _Claim:
    session_id: str
    deadline_monotonic: float

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline_monotonic


# Set by ``claim_orientation_attempt``; read by ``confirm_orientation_delivery``
# and ``settle_orientation_attempt`` later in the same hook request.
_request_claim: contextvars.ContextVar[Optional[_Claim]] = contextvars.ContextVar(
    "yoke_orientation_claim", default=None
)


def _marker(name: str) -> Path:
    from yoke_core.domain.project_scratch_dir import hook_marker_path

    return hook_marker_path(name)


def _attempt_marker(session_id: str) -> Path:
    return _marker(f"session-orientation-{session_id}")


def _delivered_marker(session_id: str) -> Path:
    return _marker(f"session-orientation-delivered-{session_id}")


def _lock(session_id: str) -> FileLock:
    return FileLock(
        str(_marker(f"session-orientation-{session_id}.lock")),
        timeout=_LOCK_TIMEOUT_SECONDS,
    )


def _exists(marker: Path) -> bool:
    try:
        return marker.exists()
    except OSError:
        return False


def _read_attempt(session_id: str) -> Optional[dict]:
    """The attempt record, ``{}`` for an unreadable one, ``None`` when absent."""
    marker = _attempt_marker(session_id)
    try:
        return json.loads(marker.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {}


def _write_attempt(claim: _Claim, state: str) -> None:
    _attempt_marker(claim.session_id).write_text(
        json.dumps({"state": state, "deadline_monotonic": claim.deadline_monotonic})
        + "\n",
        encoding="utf-8",
    )


def _claim_is_live(attempt: dict) -> bool:
    try:
        remaining = float(attempt["deadline_monotonic"]) - time.monotonic()
    except (KeyError, TypeError, ValueError):
        return False
    return (
        attempt.get("state") == _COMPOSING and 0 < remaining <= _LONGEST_CLAIM_SECONDS
    )


def orientation_delivered(session_id: str) -> bool:
    """Return whether *session_id* already received its orientation block."""
    return _exists(_delivered_marker(session_id))


def claim_orientation_attempt(
    session_id: str, deadline_monotonic: float
) -> Optional[bool]:
    """Claim *session_id*'s orientation for this request, until its deadline.

    ``None`` means compose nothing: the block was delivered, or another
    request holds a live claim. ``False`` is a first attempt; ``True`` means
    an earlier attempt was lost, so callers say so in the block they
    re-deliver. A marker store this machine cannot write degrades toward
    orienting again: a duplicated block is recoverable, a missing one is not.
    """
    claim = _Claim(session_id, deadline_monotonic)
    try:
        with _lock(session_id):
            if orientation_delivered(session_id):
                return None
            attempt = _read_attempt(session_id)
            if attempt and _claim_is_live(attempt):
                return None
            _write_attempt(claim, _COMPOSING)
    except Timeout:
        return None
    except OSError:
        attempt = None
    _request_claim.set(claim)
    return attempt is not None


def confirm_orientation_delivery(emitted_body: str) -> None:
    """Record the exact emitted context body as UTF-8 bytes and SHA-256.

    The body includes any context merged with the orientation, without its
    harness JSON envelope. It is evidence of hook emission before the
    request's deadline, not agent receipt. The deadline is checked under the
    session lock, so a newer claim cannot start between check and write.

    Callers reach here only on an allow exit code, because a deny prints its
    block message instead of the merged allow stdout and a killed hook never
    returns. Leaving delivery unconfirmed in those cases is exactly what
    makes the next context-bearing event re-deliver the block.
    """
    claim = _request_claim.get()
    if claim is None:
        return
    body = emitted_body.encode("utf-8")
    marker = _delivered_marker(claim.session_id)
    try:
        with _lock(claim.session_id):
            if claim.expired():
                return
            marker.write_text(
                json.dumps(
                    {
                        "byte_count": len(body),
                        "sha256": hashlib.sha256(body).hexdigest(),
                    }
                )
                + "\n",
                encoding="utf-8",
            )
    except Timeout as exc:
        sys.stderr.write(
            f"WARNING: orientation_delivery_lock_busy: {exc.lock_file}: another "
            "hook held this session's lock, so delivery was not recorded and the "
            "next context-bearing hook may repeat the block. If this repeats, run "
            "yoke hook resident restart from your own terminal.\n"
        )
        return
    except OSError as exc:
        sys.stderr.write(
            f"WARNING: orientation_delivery_marker_unwritable: {marker}: {exc}. "
            "Restore write access to the hook-markers directory or set "
            "YOKE_SCRATCH_ROOT to a writable path; retry the context-bearing hook.\n"
        )
        return
    _request_claim.set(None)


def settle_orientation_attempt() -> None:
    """Mark this request's unconfirmed attempt lost so the next event repairs it.

    Past its deadline the claim has already ended, and the record may be a
    newer request's.
    """
    claim = _request_claim.get()
    if claim is None:
        return
    _request_claim.set(None)
    try:
        with _lock(claim.session_id):
            if not claim.expired() and not orientation_delivered(claim.session_id):
                _write_attempt(claim, _LOST)
    except (OSError, Timeout):
        # The claim then ends at the request's deadline instead.
        return


def resets_orientation(event_name: str, payload: dict) -> bool:
    """Whether this event empties the session's context of its orientation.

    Claude and Codex fire SessionStart with ``source`` ``clear`` or
    ``compact`` after the context restarts; Cursor reports only the coming
    compaction, on ``PreCompact``. Either way the next orientation event
    must deliver the block again.
    """
    if event_name == PRE_COMPACT_EVENT:
        return True
    return (
        event_name == SESSION_START_EVENT
        and payload.get("source") in _CONTEXT_RESET_SOURCES
    )


def reset_orientation_delivery(session_id: str) -> None:
    """A cleared context needs a fresh delivery, including retry after a lost hook."""
    for marker in (_attempt_marker(session_id), _delivered_marker(session_id)):
        try:
            marker.unlink(missing_ok=True)
        except OSError as exc:
            sys.stderr.write(
                f"WARNING: orientation_delivery_reset_failed: {marker}: {exc}. "
                "Restore write access to the hook-markers directory; until then "
                "this session will not get its orientation back after compaction.\n"
            )
