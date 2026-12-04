"""Which requests are watched, who reads them, and what a read stores."""

from datetime import timedelta

from yoke_contracts.review_request import MERGED, ReviewHostError
from yoke_contracts.timestamps import utc_now
from yoke_core.domain import item_merge_receipt_document as document
from yoke_core.domain.item_json_sections import read_json_section
from yoke_core.domain.review_watch import REVIEW_WATCH_SECTION, watched_requests
from yoke_core.domain.review_watch_app import STALLED_SECONDS, observe_review_requests
from yoke_core.domain.review_watch_reads import (
    FAILING_READS,
    lease_relay_checks,
    record_read,
    relay_reads_reviews,
)
from runtime.api.domain.review_watch_test_support import ITEM, request, seed_item, seed_world
from runtime.api.domain.steering_claim_test_support import HUMAN_ACTOR_ID, PROJECT_ALPHA

MACHINE = "00000000-0000-4000-8000-000000000001"


def _state(conn, item_id=ITEM):
    return read_json_section(conn, item_id=item_id, section=REVIEW_WATCH_SECTION) or {}


def _lease(conn, now, actor=HUMAN_ACTOR_ID):
    return lease_relay_checks(
        conn, actor_id=actor, machine_id=MACHINE, project_ids=[PROJECT_ALPHA], now=now
    )


def test_only_the_opener_s_relay_is_handed_a_due_gh_read_once(test_db):
    seed_world(test_db)
    seed_item(test_db, item_id=ITEM + 1, provider="yoke-app")
    now = utc_now()
    assert _lease(test_db, now, actor=HUMAN_ACTOR_ID + 1) == []
    checks = _lease(test_db, now)
    [check] = checks
    assert (check["provider"], check["number"]) == ("gh", "12")
    assert str(ITEM) in check["public_ref"] and "item_id" not in check
    assert _lease(test_db, now) == []  # leased: a second machine waits
    assert relay_reads_reviews(test_db, actor_id=HUMAN_ACTOR_ID, project_ids=[PROJECT_ALPHA])
    watch = watched_requests(test_db, [PROJECT_ALPHA], item_ids=[ITEM])[0]
    assert record_read(test_db, watch, now=now, request=request(), lease_id="other") is None
    test_db.rollback()
    assert record_read(
        test_db, watch, now=now, request=request(), lease_id=checks[0]["lease_id"]
    ) == 0
    test_db.commit()
    assert _state(test_db)["seen"]["head_sha"] == request().head_sha
    assert "lease" not in _state(test_db)
    assert _lease(test_db, now + timedelta(seconds=30)) == []  # read a minute apart
    assert len(_lease(test_db, now + timedelta(seconds=61))) == 1


def test_a_merged_read_or_a_landed_receipt_ends_the_watch(test_db):
    seed_world(test_db)
    watch = watched_requests(test_db, [PROJECT_ALPHA])[0]
    record_read(test_db, watch, now=utc_now(), request=request(state=MERGED, merge_sha="c" * 40))
    test_db.commit()
    assert watched_requests(test_db, [PROJECT_ALPHA]) == []
    seed_item(test_db, item_id=ITEM + 1)
    document.record_entry(
        test_db, item_id=ITEM + 1, branch=f"ALPHA-{ITEM + 1}", target="main",
        merge_sha="d" * 40,
    )
    test_db.commit()
    assert watched_requests(test_db, [PROJECT_ALPHA]) == []


def test_upkeep_reads_app_requests_and_queues_what_changed(test_db):
    seed_world(test_db, provider="yoke-app")
    now = utc_now()
    reads = iter([request("yoke-app"), request("yoke-app", approved_head=True)])
    result = observe_review_requests(test_db, [PROJECT_ALPHA], now=now,
                                     read_app=lambda _watch: next(reads))
    assert result["read"] == 1 and result["notices"] == 0
    again = observe_review_requests(test_db, [PROJECT_ALPHA], now=now,
                                    read_app=lambda _watch: next(reads))
    assert again["read"] == 0  # not due yet
    later = observe_review_requests(test_db, [PROJECT_ALPHA], now=now + timedelta(seconds=60),
                                    read_app=lambda _watch: next(reads))
    assert later["notices"] == 1
    [notice] = _state(test_db)["notices"]
    assert notice["kind"] == "approved" and notice["delivered"] is False


def test_repeated_read_failures_tell_the_holder_once_with_the_cause(test_db):
    seed_world(test_db, provider="yoke-app")
    now = utc_now()

    def refuse(_watch):
        raise ReviewHostError("review_sign_in_expired", "run `yoke github connect`")

    for minute in range(FAILING_READS + 2):
        observe_review_requests(test_db, [PROJECT_ALPHA], now=now + timedelta(minutes=minute),
                                read_app=refuse)
    state = _state(test_db)
    assert state["read_error"]["count"] == FAILING_READS + 2
    [notice] = state["notices"]
    assert notice["kind"] == "read_failing"
    assert "review_sign_in_expired" in notice["text"] and "yoke github connect" in notice["text"]


def test_a_gh_watch_no_relay_reads_is_reported_stalled_once(test_db):
    seed_world(test_db)
    now = utc_now()
    observe_review_requests(test_db, [PROJECT_ALPHA], now=now)  # watch begins
    observe_review_requests(test_db, [PROJECT_ALPHA], now=now + timedelta(seconds=60))
    assert not _state(test_db).get("notices")
    stalled = now + timedelta(seconds=STALLED_SECONDS + 1)
    observe_review_requests(test_db, [PROJECT_ALPHA], now=stalled)
    observe_review_requests(test_db, [PROJECT_ALPHA], now=stalled + timedelta(minutes=5))
    [notice] = _state(test_db)["notices"]
    assert notice["kind"] == "watch_stalled" and "yoke relay status" in notice["text"]


def test_a_relay_that_takes_reads_but_never_answers_is_not_told_to_start(test_db):
    seed_world(test_db)
    now = utc_now()
    observe_review_requests(test_db, [PROJECT_ALPHA], now=now)  # watch begins
    stalled = now + timedelta(seconds=STALLED_SECONDS + 1)
    assert len(_lease(test_db, stalled - timedelta(seconds=30))) == 1
    observe_review_requests(test_db, [PROJECT_ALPHA], now=stalled)
    assert not _state(test_db).get("notices")  # it may still be reading
    for minutes in (3, 4):
        observe_review_requests(
            test_db, [PROJECT_ALPHA], now=stalled + timedelta(minutes=minutes)
        )
    [notice] = _state(test_db)["notices"]
    assert notice["kind"] == "watch_stalled" and MACHINE in notice["text"]
    assert "relay.stderr.log" in notice["text"]
    assert "relay install" not in notice["text"]
    # Later that relay goes quiet altogether: now starting it is the fix.
    observe_review_requests(
        test_db, [PROJECT_ALPHA], now=stalled + timedelta(seconds=STALLED_SECONDS + 60)
    )
    assert "yoke relay install" in _state(test_db)["notices"][-1]["text"]
