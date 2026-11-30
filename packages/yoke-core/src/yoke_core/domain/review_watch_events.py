"""What changed on a review request between two reads, as holder notices.

Each read is compared with the last one stored for the item. The comparison
is of states, not of a host's event stream, so a watch that was down for an
hour still reports the approval it missed once it reads again, and reading
the same state twice reports nothing. Each notice carries a key naming the
exact change (the reviewer, the commit, the comment count), which is what
keeps a notice from being queued twice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from yoke_contracts.review_request import CLOSED, MERGED, OPEN, ReviewRequest

APPROVED = "approved"
CHANGES_REQUESTED = "changes_requested"
COMMENTED = "commented"
MERGED_ON_HOST = "merged"
CLOSED_ON_HOST = "closed"
READ_FAILING = "read_failing"
WATCH_STALLED = "watch_stalled"


@dataclass(frozen=True)
class ReviewEvent:
    key: str
    kind: str
    text: str


def review_events(
    previous: Optional[ReviewRequest],
    current: ReviewRequest,
    *,
    public_ref: str,
    command: str,
) -> list[ReviewEvent]:
    """The notices ``current`` owes the holder after ``previous``.

    The first read of a request has no previous state: an approval, a change
    request, a merge or a close already on it is still news to the holder,
    but comments already there when the watch began are not counted.
    """
    where = current.describe()
    rerun = f"rerun `{command}`"
    rerun_first = f"Rerun `{command}`"
    events: list[ReviewEvent] = []
    if current.state == MERGED and (previous is None or previous.state != MERGED):
        events.append(ReviewEvent(
            f"merged:{current.number}:{current.merge_sha}", MERGED_ON_HOST,
            f"Review: {where} for {public_ref} was merged on the host"
            + (f" as {current.merge_sha[:12]}" if current.merge_sha else "")
            + f". {rerun_first} to prove the landing and close the item out.",
        ))
        return events
    if current.state == CLOSED and (previous is None or previous.state != CLOSED):
        events.append(ReviewEvent(
            f"closed:{current.number}:{current.head_sha}", CLOSED_ON_HOST,
            f"Review: {where} for {public_ref} was closed without merging; nothing "
            f"landed. Reopen it on the host and {rerun}, or decide with your "
            "steering seat what happens to the item.",
        ))
        return events
    if current.state != OPEN:
        return events
    before = set(previous.changes_requested) if previous is not None else set()
    if previous is not None and previous.head_sha != current.head_sha:
        before = set()
    asked = [who for who in current.changes_requested if who not in before]
    if asked:
        events.append(ReviewEvent(
            f"changes:{current.number}:{current.head_sha}:{','.join(sorted(asked))}",
            CHANGES_REQUESTED,
            f"Review: {', '.join(asked)} requested changes on {where} for "
            f"{public_ref}. Read the review on the host, make the changes in the "
            f"lane, commit, and {rerun} to submit the new commit.",
        ))
    was_approved = (
        previous is not None
        and previous.approved_head
        and previous.head_sha == current.head_sha
    )
    if current.approved_head and not was_approved:
        events.append(ReviewEvent(
            f"approved:{current.number}:{current.head_sha}", APPROVED,
            f"Review: {where} for {public_ref} is approved at "
            f"{current.head_sha[:12]}. {rerun_first} to merge it once its "
            "required checks pass.",
        ))
    if previous is not None and current.comments > previous.comments:
        added = current.comments - previous.comments
        events.append(ReviewEvent(
            f"comments:{current.number}:{current.comments}", COMMENTED,
            f"Review: {added} new comment{'s' if added != 1 else ''} or "
            f"review{'s' if added != 1 else ''} on {where} for {public_ref}. Read "
            f"them on the host; change the lane and {rerun} if they ask for it.",
        ))
    return events


def read_failing_event(
    *, public_ref: str, where: str, code: str, message: str, since: str
) -> ReviewEvent:
    """The holder's notice that the watch cannot read the request."""
    return ReviewEvent(
        f"read-failing:{code}:{since}", READ_FAILING,
        f"Review notices for {public_ref} are paused: {where} could not be read "
        f"since {since} ({code}: {message}). Fix that, and the next read reports "
        "anything that changed meanwhile; until then check the request on the "
        "host yourself.",
    )


def watch_stalled_event(
    *, public_ref: str, where: str, provider: str, since: str
) -> ReviewEvent:
    """The holder's notice that no relay has read a ``gh``/``glab`` request."""
    return ReviewEvent(
        f"stalled:{since}", WATCH_STALLED,
        f"Review notices for {public_ref} are paused: no relay of the developer "
        f"who opened {where} has read it with `{provider}` since {since}. Start "
        "that machine's relay (`yoke relay status` shows it; `yoke relay install` "
        "repairs it); its next read reports anything that changed meanwhile. "
        "Until then check the request on the host yourself.",
    )


def reads_unanswered_event(
    *, public_ref: str, where: str, machine_id: str, taken: str, since: str
) -> ReviewEvent:
    """The holder's notice that a running relay takes reads but reports none."""
    return ReviewEvent(
        f"unanswered:{since}", WATCH_STALLED,
        f"Review notices for {public_ref} are paused: the relay on machine "
        f"{machine_id} took the read of {where} at {taken} but sent back no result, "
        f"and none has arrived since {since}. That relay is running, so starting it "
        "will not help: its review check is failing. The cause is in the `relay "
        "review` lines of that machine's relay.stderr.log, in the state directory "
        "`yoke relay status` shows. Update Yoke there; the next good read reports "
        "anything that changed meanwhile. Until then check the request on the host "
        "yourself.",
    )


__all__ = [
    "APPROVED",
    "CHANGES_REQUESTED",
    "CLOSED_ON_HOST",
    "COMMENTED",
    "MERGED_ON_HOST",
    "READ_FAILING",
    "ReviewEvent",
    "WATCH_STALLED",
    "read_failing_event",
    "reads_unanswered_event",
    "review_events",
    "watch_stalled_event",
]
