"""Review notices reach whoever holds the item, once, and wait when nobody does."""

import json
from datetime import timedelta

from yoke_contracts.session_control.wake import EXPLICIT_WAKE_ROUTING_FLAG
from yoke_contracts.timestamps import utc_now
from yoke_core.domain.handlers.claims_work import _hand_over_review_notices
from yoke_core.domain.review_watch import watched_requests
from yoke_core.domain.review_watch_app import STALLED_SECONDS, observe_review_requests
from yoke_core.domain.review_watch_delivery import deliver_review_notices, waiting_notices
from yoke_core.domain.review_watch_reads import record_read
from runtime.api.domain.review_watch_test_support import (
    ITEM,
    end_session,
    hold,
    recipients,
    request,
    seed_world,
)
from runtime.api.domain.steering_claim_test_support import PROJECT_ALPHA


def _read(conn, now, **changes):
    watch = watched_requests(conn, [PROJECT_ALPHA], item_ids=[ITEM])[0]
    added = record_read(conn, watch, now=now, request=request(**changes))
    conn.commit()
    deliver_review_notices(conn, ITEM, now=now)
    conn.commit()
    return added


def _inject(conn, session_id):
    """The session's next prompt reads its pending messages."""
    conn.execute(
        "UPDATE session_message_recipients SET state='injected', "
        "last_injected_at=CURRENT_TIMESTAMP, injection_count=1 WHERE session_id=%s",
        (session_id,),
    )
    conn.commit()


def _claim_held(conn, session_id):
    row = conn.execute(
        "SELECT COUNT(*) FROM work_claims WHERE session_id=%s AND released_at IS NULL",
        (session_id,),
    ).fetchone()
    return int(row[0]) == 1


def test_idle_person_opened_session_gets_queued_feedback_once_and_keeps_the_claim(test_db):
    seed_world(test_db)
    hold(test_db, "person")
    now = utc_now()
    _read(test_db, now)
    assert _read(test_db, now + timedelta(minutes=1), changes_requested=("rita",)) == 1
    for minute in range(2, 5):  # the session stays idle while the watch keeps reading
        _read(test_db, now + timedelta(minutes=minute), changes_requested=("rita",))
        observe_review_requests(test_db, [PROJECT_ALPHA], now=now + timedelta(minutes=minute))
    [(session, body)] = recipients(test_db)
    assert session == "person" and "rita requested changes" in body
    _inject(test_db, "person")
    deliver_review_notices(test_db, ITEM, now=now + timedelta(minutes=6))
    test_db.commit()
    assert waiting_notices(test_db, ITEM) == []
    assert len(recipients(test_db)) == 1
    assert _claim_held(test_db, "person")


def test_ended_session_s_notice_reaches_the_new_holder(test_db):
    seed_world(test_db)
    hold(test_db, "first")
    now = utc_now()
    _read(test_db, now, approved_head=True)
    end_session(test_db, "first")  # ended before its next prompt read it
    hold(test_db, "second")
    deliver_review_notices(test_db, ITEM, now=now + timedelta(minutes=1))
    test_db.commit()
    assert [s for s, _ in recipients(test_db)] == ["first", "second"]
    assert "approved" in recipients(test_db)[1][1]


def test_unheld_item_waits_and_the_next_claimant_gets_the_notices(test_db):
    seed_world(test_db)
    now = utc_now()
    _read(test_db, now)
    _read(test_db, now + timedelta(minutes=1), approved_head=True, comments=2)
    counts = deliver_review_notices(test_db, ITEM, now=now)
    test_db.commit()
    assert counts == {"delivered": 0, "queued": 0, "waiting": 2}
    assert recipients(test_db) == []
    assert [n["kind"] for n in waiting_notices(test_db, ITEM)] == ["approved", "commented"]
    hold(test_db, "claimant")
    assert _hand_over_review_notices(test_db, ITEM) == {"sent": 2}
    assert [s for s, _ in recipients(test_db)] == ["claimant", "claimant"]


def test_stopped_launched_worker_is_woken_through_the_existing_route(test_db):
    seed_world(test_db)
    hold(test_db, "worker", launch_origin="yoke")
    _read(test_db, utc_now(), state="closed")
    row = test_db.execute(
        "SELECT routing_snapshot FROM session_message_recipients WHERE session_id=%s",
        ("worker",),
    ).fetchone()
    snapshot = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    assert snapshot[EXPLICIT_WAKE_ROUTING_FLAG] is True
    [(_, body)] = recipients(test_db)
    assert "closed without merging" in body


def test_relay_downtime_pauses_loudly_then_reports_what_it_missed(test_db):
    seed_world(test_db)
    hold(test_db, "holder")
    now = utc_now()
    _read(test_db, now)
    observe_review_requests(test_db, [PROJECT_ALPHA],
                            now=now + timedelta(seconds=STALLED_SECONDS + 5))
    assert "paused" in recipients(test_db)[-1][1]
    # The relay is back: the approval given while it was down is still news.
    _read(test_db, now + timedelta(seconds=STALLED_SECONDS + 120), approved_head=True)
    bodies = [body for _, body in recipients(test_db)]
    assert len(bodies) == 2 and "approved" in bodies[-1]


def test_claim_reassignment_sends_undelivered_notices_to_the_new_holder_only(test_db):
    seed_world(test_db)
    hold(test_db, "old")
    now = utc_now()
    _read(test_db, now, approved_head=True)
    _inject(test_db, "old")
    _read(test_db, now + timedelta(minutes=1), approved_head=True, comments=1)
    _read(test_db, now + timedelta(minutes=2), approved_head=True, comments=3)
    end_session(test_db, "old")
    hold(test_db, "new")
    assert _hand_over_review_notices(test_db, ITEM) == {"sent": 2}
    sent = recipients(test_db)
    # The approval "old" read stays with it; both unread comment notices move.
    assert sorted(s for s, _ in sent) == ["new", "new", "old", "old", "old"]
    to_new = [body for session, body in sent if session == "new"]
    assert not any("approved" in body for body in to_new)
    assert any("2 new comments" in body for body in to_new)
