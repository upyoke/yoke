"""A relay's whole review cycle through the real client gate and dispatcher.

The relay reads what dispatch answers, not what the handler returned: the
response step renames item keys, and the request gate refuses internal ones.
"""

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_contracts.api.function_call import FunctionCallRequest, TargetRef
from yoke_contracts.public_item_contract import public_item_request_error
from yoke_contracts.session_control.function_ids import (
    RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
)
from yoke_contracts.session_control.review_watch import READER_CRASHED
from yoke_contracts.timestamps import format_instant, utc_now
from yoke_core.domain.item_json_sections import read_json_section
from yoke_core.domain.machine_registry import register_machine
from yoke_core.domain.review_watch import (
    REVIEW_WATCH_SECTION,
    save,
    watched_requests,
)
from yoke_core.domain.review_watch_reads import FAILING_READS
from yoke_core.domain.yoke_function_dispatch import dispatch
from yoke_harness import session_relay_review_checks as relay
from runtime.api.domain.review_watch_test_support import (
    ITEM,
    hold,
    recipients,
    request,
    seed_world,
)
from runtime.api.domain.steering_claim_test_support import HUMAN_ACTOR_ID, PROJECT_ALPHA

MACHINE = "00000000-0000-4000-8000-000000000001"
INVENTORY = SimpleNamespace(
    relay_id=f"machine:{MACHINE}", machine_id=MACHINE, project_ids=(PROJECT_ALPHA,)
)


def _call(wire):
    """The relay's dispatcher: the client's gate, then the real dispatcher."""

    def call(*, function_id, target, payload, timeout_s):
        typed = FunctionCallRequest.model_validate({
            "function": function_id,
            "actor": {"actor_id": str(HUMAN_ACTOR_ID), "session_id": "relay"},
            "target": target.model_dump(),
            "payload": payload,
        })
        assert public_item_request_error(typed) is None
        return dispatch(typed.model_dump(mode="json") if wire else typed)

    return call


def _world(conn):
    seed_world(conn)
    # A ref whose number is not the internal id cannot pass for one.
    conn.execute(
        "UPDATE projects SET public_item_prefix='ALPHA' WHERE id=%s", (PROJECT_ALPHA,)
    )
    conn.execute("UPDATE items SET project_sequence=7 WHERE id=%s", (ITEM,))
    register_machine(
        conn, machine_id=MACHINE, name="dev", actor_id=HUMAN_ACTOR_ID, now=utc_now()
    )
    conn.commit()
    hold(conn, "holder")


def _state(conn):
    conn.rollback()
    return read_json_section(conn, item_id=ITEM, section=REVIEW_WATCH_SECTION) or {}


def _poll(wire, read):
    return relay.check_review_requests(
        _call(wire), INVENTORY, read=read, reachable=lambda _host: True,
        checkouts=lambda: {PROJECT_ALPHA: Path("/repo")},
        provider_host=lambda _root: "github.com",
    )


def _make_due(conn):
    [watch] = watched_requests(conn, [PROJECT_ALPHA])
    earlier = format_instant(utc_now() - timedelta(minutes=2))
    if watch.state.get("read_at"):
        watch.state["read_at"] = earlier
    if watch.state.get("read_error"):
        watch.state["read_error"]["at"] = earlier
    save(conn, watch)
    conn.commit()


@pytest.mark.parametrize("wire", [False, True], ids=["in-process", "https"])
def test_claim_read_and_report_reach_the_holder(test_db, wire):
    _world(test_db)
    assert _poll(wire, lambda *_: request()) == {
        "state": "reported", "checked": 1, "failed": 0
    }
    state = _state(test_db)
    assert state["read_at"] and "lease" not in state
    _make_due(test_db)
    outcome = _poll(wire, lambda *_: request(changes_requested=("rita",), comments=2))
    assert outcome["state"] == "reported"
    bodies = [body for session, body in recipients(test_db) if session == "holder"]
    assert len(bodies) == 2
    assert any("rita requested changes" in body for body in bodies)
    assert any("2 new comments" in body for body in bodies)


def test_a_reader_crash_is_reported_and_the_holder_is_told_the_cause(test_db):
    _world(test_db)

    def crash(*_):
        raise FileNotFoundError("gh")

    for _ in range(FAILING_READS):
        assert _poll(True, crash) == {"state": "reported", "checked": 1, "failed": 1}
        _make_due(test_db)
    assert _state(test_db)["read_error"]["code"] == READER_CRASHED
    [(session, body)] = recipients(test_db)
    assert session == "holder"
    assert READER_CRASHED in body and "FileNotFoundError: gh" in body
    assert "relay install" not in body


def test_a_result_for_an_unwatched_item_or_a_lapsed_lease_is_refused(test_db):
    _world(test_db)
    call = _call(True)
    base = {
        "relay_id": INVENTORY.relay_id, "machine_id": MACHINE, "projects": [PROJECT_ALPHA],
    }
    answer = call(
        function_id=RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
        target=TargetRef(kind="global"),
        payload={**base, "results": [
            {"public_ref": "ALPHA-7", "lease_id": "lapsed", "error_code": "x"},
            {"public_ref": "ALPHA-8", "lease_id": "none", "error_code": "x"},
        ]},
        timeout_s=5,
    )
    assert answer.success and answer.result["recorded"] == 0
    assert answer.result["refused"] == [
        {"public_ref": "ALPHA-7", "reason": "review_lease_mismatch"},
        {"public_ref": "ALPHA-8", "reason": "review_watch_ended"},
    ]
    assert "read_error" not in _state(test_db)
