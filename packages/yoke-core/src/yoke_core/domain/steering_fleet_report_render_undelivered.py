"""The line for envelopes a recipient has not read, and why.

Undelivered is where one visible symptom has several causes, and telling
them apart is the whole value of the line. A plane that never tried, one
whose every attempt refused for a nameable reason, one already escalated to
a wake, one whose wake the machine keeps holding because a native turn for
that session is already running, one only a person typing in a desktop chat
can feed, a recipient busy inside a tool call, and a recipient that is gone
all read as "nothing arrived" and want different responses from the seat --
or, for some of those groups, no response at all.

So the state decides the words. A waiting shape says it is waiting, and
never borrows the vocabulary of a failure; a gone recipient names the loss
and stops, because there is no route to suggest and nothing to revive.
"""

from __future__ import annotations

from yoke_contracts.timestamps import format_instant

from typing import Sequence

from yoke_contracts.session_control.evidence_fetch import evidence_pull_suffix
from yoke_contracts.session_control.liveness import IN_FLIGHT_CEILING_SECONDS
from yoke_core.domain.session_message_ended_recipient import cancel_recovery
from yoke_core.domain.steering_fleet_report import UndeliveredMessages
from yoke_core.domain.steering_fleet_report_render_text import (
    SECTION_LIMIT,
    capped,
    minutes,
)
from yoke_core.domain.steering_fleet_report_delivery_states import (
    ATTEMPT_FAILED,
    ATTEMPT_IN_FLIGHT,
    AWAITING_ATTEMPT,
    HELD_BEHIND_SUBAGENT,
    IN_DELIVERY_STATES,
    NEVER_ATTEMPTED,
    RECIPIENT_ENDED,
    RECIPIENT_TERMINATED,
    TURN_IN_FLIGHT,
    WAKE_HELD_FOR_NATIVE_TURN,
    WAKE_DRAINING,
)

#: What each state is, in the seat's terms. The two waiting shapes say so
#: outright: a queued delivery read as a failure sends the seat after work
#: that was about to happen on its own.
_STATE_PHRASES = {
    NEVER_ATTEMPTED: "never injected, no delivery attempted",
    ATTEMPT_IN_FLIGHT: "delivery in flight — waiting",
    AWAITING_ATTEMPT: "queued for next hook — waiting",
    RECIPIENT_ENDED: "recipient session ended",
    RECIPIENT_TERMINATED: "recipient session terminated",
}

#: States where naming a wake would be wrong: one has a hook already coming,
#: two have no recipient left to wake, and one already named the wake it is
#: holding, so appending "wake escalated" to it would read as progress.
_NO_WAKE_STATES = frozenset(
    {
        TURN_IN_FLIGHT,
        RECIPIENT_ENDED,
        RECIPIENT_TERMINATED,
        WAKE_HELD_FOR_NATIVE_TURN,
    }
)


def _references(entry: UndeliveredMessages) -> str:
    """Name the envelopes so the seat can read them, not just count them."""
    if not entry.message_ids:
        return ""
    shown = " ".join(entry.message_ids)
    remaining = entry.envelope_count - len(entry.message_ids)
    return f" [{shown}{f' +{remaining}' if remaining > 0 else ''}]"


def _state_phrase(entry: UndeliveredMessages) -> str:
    if entry.delivery_state == NEVER_ATTEMPTED and entry.queued_wake:
        # "No delivery attempted" is true and useless here: a wake WAS asked
        # for, the plane never picked it up, and that queued receipt is what
        # refuses the seat's next wake. Saying so is what makes the row
        # actionable rather than a restatement of the silence.
        return "never injected, wake queued but unattempted"
    if entry.delivery_state == NEVER_ATTEMPTED and entry.wake_releasable_at:
        # The same queued receipt, still inside the grace the wake command
        # gives it: a re-run now is refused as in flight, so the row names
        # when a release becomes possible rather than offering one.
        return (
            "never injected, wake queued but unattempted — releasable at "
            f"{format_instant(entry.wake_releasable_at)}"
        )
    if entry.delivery_state == WAKE_DRAINING:
        positions = ", ".join(
            f"{message_id}: {position}"
            for message_id, position in entry.wake_queue_positions
        )
        label = "positions" if len(entry.wake_queue_positions) > 1 else "position"
        return f"queued in machine wake queue, {label} {positions} — waiting"
    if entry.delivery_state == TURN_IN_FLIGHT:
        return (
            f"recipient turn in flight since {format_instant(entry.turn_in_flight_since)} — "
            "waits for that call's hook, no resume"
        )
    if entry.delivery_state == ATTEMPT_FAILED:
        return f"never injected, last attempt failed ({entry.diagnostic})"
    if entry.delivery_state == HELD_BEHIND_SUBAGENT:
        return _held_behind_subagent(entry)
    if entry.delivery_state == WAKE_HELD_FOR_NATIVE_TURN and entry.held_turn_ended_at:
        return _held_after_turn(entry)
    if entry.delivery_state == WAKE_HELD_FOR_NATIVE_TURN:
        # Say what is holding it, whether that thing is moving, and what ends
        # the hold. The seat's only lever is the native itself, so the line
        # names it rather than suggesting another wake, which the machine
        # would hold for the same reason.
        return (
            "never injected, wake held — native turn running "
            f"for this session{_held_silence(entry)}; it delivers at that "
            f"session's next tool call or when its turn ends{_held_terminate(entry)}"
        )
    phrase = _STATE_PHRASES[entry.delivery_state]
    if entry.recipient_gone_at:
        # The loss is the finding. Nothing can revive that session, so the
        # named recovery is for the sender or seat to cancel the envelope
        # rather than to recruit a successor that cannot acknowledge it.
        settle = cancel_recovery(entry.message_ids[0] if entry.message_ids else None)
        return (
            f"{phrase} {format_instant(entry.recipient_gone_at)} — no delivery route remains; "
            f"read `yoke messages get {entry.message_ids[0] if entry.message_ids else 'MESSAGE-ID'}`; "
            f"handle the work or re-address it, then sender actor/project admin may settle with `{settle}`"
        )
    return phrase


def _wake_suffix(entry: UndeliveredMessages) -> str:
    """Who owes the next move, for the states where anyone still does.

    An already-escalated recipient is a wake in flight rather than one the
    seat owes by hand, so the line says which absence authorized it. A
    desktop recipient is neither: Yoke never resumes one, so the line asks
    for the only thing that delivers it instead of naming a revive recipe.
    A queued-but-unattempted wake outranks the escalation note, because the
    escalation on that row describes the attempt that never happened; one
    still inside its grace names no move, since the release would refuse.
    """
    if entry.delivery_state in _NO_WAKE_STATES:
        return ""
    if (
        entry.delivery_state in IN_DELIVERY_STATES
        or entry.delivery_state == ATTEMPT_FAILED
    ):
        # A hook already coming, or a named failure, is not an operator who
        # has not typed. Desktop copy there hid a hundred expired leases.
        return ""
    if entry.queued_wake and not entry.operator_wake:
        # The recovery is the same command that was already asked for: it
        # releases the queued receipt that outlived its window and takes a
        # fresh route decision, so whatever refused the first attempt now
        # refuses by name instead of blocking silently.
        return (
            f", re-run `yoke session-control session wake {entry.session_id}` "
            "to release and retry the queued wake"
        )
    if entry.wake_releasable_at and not entry.operator_wake:
        return ""
    if entry.operator_wake:
        return ", operator wake needed — ask them to type in that chat"
    if entry.wake_escalation:
        # An escalation is the relay resuming this same session from its
        # transcript. A gone process is resumable, so the recovery is another
        # resume; terminating it loses the session's identity, claims and lane.
        return (
            f", wake escalated ({entry.wake_escalation}) — the relay resumes this "
            "same session; if nothing is delivered, re-run "
            f"`yoke session-control session wake {entry.session_id}`; terminate "
            "only when that wake reports the transcript gone"
        )
    return ""


def _stamp(value: object) -> str:
    return format_instant(value) if value is not None else "unknown"


def _held_behind_subagent(entry: UndeliveredMessages) -> str:
    """Only a subagent's hooks are running; the parent's own next hook delivers.

    Both clocks are named because they answer different questions: how long
    the parent has run no hook of its own, and how long the subagent that
    holds the session has been working.
    """
    agent = entry.held_subagent_type or "unknown"
    declined = (
        f", last subagent decline {_stamp(entry.held_declined_at)}"
        if entry.held_declined_at is not None
        else ""
    )
    return (
        f"held — parent idle since {_stamp(entry.parent_idle_since)}, subagent "
        f"{agent} running since {_stamp(entry.held_subagent_since)}{declined}, "
        "delivers on the parent's next hook"
    )


def _held_after_turn(entry: UndeliveredMessages) -> str:
    """A native whose turn ended but whose process is still running.

    With a background command under it, that native is not stuck: it takes
    its next turn, and delivers, when the command returns. So the line names
    the command, which is the seat's lever -- ending it delivers now.
    Terminating the session would lose the session for nothing. With none,
    there is no command to end, so the line claims no such lever.
    """
    ended = format_instant(entry.held_turn_ended_at)
    child = entry.held_background_child
    if child is None:
        return (
            f"never injected, wake held — turn ended at {ended}; process "
            f"outlived its turn with no background child{_held_silence(entry)}; "
            "delivers at its next turn or after it exits"
            f"{_held_terminate(entry)}"
        )
    pid, command = child
    others = entry.held_background_count - 1
    more = f" (+{others} more)" if others > 0 else ""
    return (
        f"never injected, wake held — turn ended at {ended}; process held by "
        f"background child {pid} `{command}`{more}{_held_silence(entry)}; "
        "delivers when it returns; ending it delivers now"
    )


def _held_terminate(entry: UndeliveredMessages) -> str:
    """The terminate lever, offered only once the turn could be residue.

    A turn silent for less than the widest watcher budget may still be
    waiting on a slow call, so terminating it would lose the session for a
    stall that ends on its own. Past that ceiling, or when the silence was
    never measured, the lever is named.
    """
    silent = entry.held_native_silent_for_seconds
    if silent is not None and silent < IN_FLIGHT_CEILING_SECONDS:
        return ""
    return (
        "; to end it: "
        f"`yoke sessions terminate {entry.session_id} --reason ...`"
    )


def _held_silence(entry: UndeliveredMessages) -> str:
    """How long the holding native has said nothing, when that is known.

    A held wake reads the same whether the turn behind it is thinking or
    has stopped, and the seat's decision differs entirely between those.
    Native output and recorded tool calls bound that silence; an unknown age says
    nothing rather than implying zero.
    """
    silent = entry.held_native_silent_for_seconds
    if silent is None:
        return ""
    observed = entry.held_native_observed_at
    as_of = observed.strftime("%H:%MZ") if observed else "unknown observation time"
    return f" and silent for {minutes(silent)} as of {as_of}"


def undelivered_line(entry: UndeliveredMessages) -> str:
    return (
        f"  session {entry.session_id}  {entry.envelope_count} message(s)"
        f"{_references(entry)}"
        f"{f' ({entry.public_ref}, project {entry.item_project})' if entry.public_ref else ''}, oldest {minutes(entry.oldest_seconds)}, "
        f"{_state_phrase(entry)}{_wake_suffix(entry)}"
        f"{evidence_pull_suffix(entry.session_id, entry.evidence_id)}"
    )


def undelivered_lines(entries: Sequence[UndeliveredMessages]) -> list[str]:
    lines = [undelivered_line(entry) for entry in entries[:SECTION_LIMIT]]
    return capped(lines, len(entries))


__all__ = ["undelivered_line", "undelivered_lines"]
