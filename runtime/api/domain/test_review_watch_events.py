"""Review reads compare as states: each change is reported once, by its key."""

from yoke_contracts.review_request import CLOSED, MERGED, request_from_snapshot, request_snapshot
from yoke_core.domain.review_watch_events import (
    APPROVED,
    CHANGES_REQUESTED,
    CLOSED_ON_HOST,
    COMMENTED,
    MERGED_ON_HOST,
    review_events,
)
from runtime.api.domain.review_watch_test_support import HEAD, NEXT_HEAD, request

REF, COMMAND = "ALPHA-1", "yoke merge item ALPHA-1"


def _kinds(previous, current):
    return [e.kind for e in review_events(previous, current, public_ref=REF, command=COMMAND)]


def test_first_read_reports_what_is_already_decided_but_not_old_comments():
    assert _kinds(None, request(comments=4)) == []
    assert _kinds(None, request(approved_head=True)) == [APPROVED]
    assert _kinds(None, request(changes_requested=("rita",))) == [CHANGES_REQUESTED]


def test_same_state_twice_reports_nothing():
    seen = request(approved_head=True, comments=2, changes_requested=("rita",))
    assert _kinds(seen, seen) == []


def test_each_change_is_reported_with_the_rerun_command():
    before = request(comments=1)
    after = request(approved_head=True, comments=3, changes_requested=("rita", "sam"))
    events = review_events(
        request(comments=1, changes_requested=("rita",)), after,
        public_ref=REF, command=COMMAND,
    )
    assert [e.kind for e in events] == [CHANGES_REQUESTED, APPROVED, COMMENTED]
    assert "sam requested changes" in events[0].text and "rita" not in events[0].text
    assert all(COMMAND in e.text for e in events)
    assert "2 new comments" in events[2].text
    assert _kinds(before, after)[0] == CHANGES_REQUESTED


def test_a_new_head_resets_approval_and_change_requests():
    approved = request(approved_head=True, changes_requested=("rita",))
    pushed = request(head_sha=NEXT_HEAD, approved_head=True, changes_requested=("rita",))
    assert _kinds(approved, pushed) == [CHANGES_REQUESTED, APPROVED]


def test_merge_and_close_on_the_host_are_reported_once_and_alone():
    merged = request(state=MERGED, merge_sha="c" * 40, comments=9)
    events = review_events(request(), merged, public_ref=REF, command=COMMAND)
    assert [e.kind for e in events] == [MERGED_ON_HOST]
    assert "cccccccccccc" in events[0].text and "close the item out" in events[0].text
    assert _kinds(merged, merged) == []
    assert _kinds(request(), request(state=CLOSED)) == [CLOSED_ON_HOST]


def test_a_relay_snapshot_round_trips_and_refuses_garbage():
    seen = request(approved_head=True, changes_requested=("rita",), comments=3)
    assert request_from_snapshot(request_snapshot(seen)) == seen
    assert request_from_snapshot({"provider": "svn", "number": "1", "state": "open"}) is None
    assert request_from_snapshot({**request_snapshot(seen), "comments": "x"}) is None
    assert request_from_snapshot("nope") is None
    assert HEAD in request_snapshot(seen).values()
