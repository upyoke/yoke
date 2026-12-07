"""Reset and verify run under the caller's own plain host lease and keep it.

A session that took ``QA_HOST:<machine>`` with ``yoke claims
coordination-claim acquire`` cleans up, resets, verifies and only then
releases, so no other session can take the host while it is dirty.
"""

from __future__ import annotations

import pytest

from runtime.api.domain.machine_operation_test_support import (
    ACTOR,
    MACHINE,
    operation_request,
)
from runtime.api.domain.machine_qa_host_test_support import configure_test_machine
from runtime.api.domain.machine_qa_session_seed import seed_qa_session
from runtime.api.domain.machine_qa_test_support import FakeHostControl
from yoke_contracts.api.function_call import ActorContext
from yoke_core.domain.coordination_claims import acquire, get_claim, release
from yoke_core.domain.handlers.machine_qa_execution_abort import handle_operation_abort
from yoke_core.domain.handlers.machine_qa_operation import (
    handle_operation_begin,
    handle_operation_submit,
)
from yoke_core.domain.host_control_runner import (
    clear_host_control_factory,
    register_host_control_factory,
)
from yoke_core.domain.machine_operation_recording import (
    recorded_test_machine_operation,
)
from yoke_core.domain.machine_qa_capability import host_claim_target
from yoke_core.domain.machine_qa_local_execution import execute_host_operation_contract

pytestmark = pytest.mark.usefixtures("hosted_prod_connection")

PLAIN_REASON = "lab cleanup before handing back"


@pytest.fixture
def plain_lease(test_db, tmp_path, monkeypatch):
    configure_test_machine(test_db, tmp_path, monkeypatch)
    lease = acquire(
        test_db, host_claim_target(MACHINE), ACTOR.session_id, reason=PLAIN_REASON
    )
    test_db.commit()
    control = FakeHostControl()
    register_host_control_factory(lambda _material: control)
    try:
        yield test_db, lease
    finally:
        clear_host_control_factory()


def _begin(operation, actor=ACTOR):
    request = operation_request(
        {"project": "yoke", "operation": operation, "test_machine": MACHINE}
    )
    return handle_operation_begin(request.model_copy(update={"actor": actor}))


def _run(operation):
    begun = _begin(operation)
    assert begun.primary_success, begun.error
    contract = begun.result_payload["execution"]
    payload = execute_host_operation_contract(contract).payload
    submitted = handle_operation_submit(operation_request({"project": "yoke", **payload}))
    assert submitted.primary_success, submitted.error
    return contract, payload, submitted.result_payload


def _abort(contract, reason):
    return handle_operation_abort(
        operation_request(
            {
                "project": "yoke",
                "operation": contract["operation"],
                "lease_id": contract["lease_id"],
                "contract_digest": contract["contract_digest"],
                "reason": reason,
            }
        )
    )


def _assert_held(conn, lease):
    kept = get_claim(conn, lease.id)
    assert kept.is_active
    assert kept.session_id == ACTOR.session_id
    assert kept.reason == PLAIN_REASON


def test_reset_then_verify_run_on_the_plain_lease_and_keep_it(plain_lease):
    conn, lease = plain_lease

    reset, _, reset_result = _run("reset")
    assert reset["lease_id"] == lease.id
    assert reset_result["status"] == "verified"
    _assert_held(conn, lease)

    verify, verify_payload, verified = _run("verify")
    assert verify["lease_id"] == lease.id
    assert verified["status"] == "verified"
    _assert_held(conn, lease)

    replay = handle_operation_submit(
        operation_request({"project": "yoke", **verify_payload})
    )
    assert replay.primary_success, replay.error
    assert replay.result_payload["performed_at"] == verified["performed_at"]
    _assert_held(conn, lease)

    release(conn, lease.id, "lab handed back")
    conn.commit()
    assert not get_claim(conn, lease.id).is_active


def test_running_operation_marks_the_borrow_and_refuses_a_second(plain_lease):
    conn, lease = plain_lease
    begun = _begin("reset")
    assert begun.primary_success, begun.error
    contract = begun.result_payload["execution"]
    marked = get_claim(conn, lease.id).reason
    assert marked == f"{PLAIN_REASON}:operation:{contract['contract_digest']}"

    second = _begin("verify")
    assert not second.primary_success
    assert "test_machine_operation_running" in second.error.message
    assert "finish or abort it" in second.error.message
    assert get_claim(conn, lease.id).reason == marked


@pytest.mark.parametrize("reason", ["local_execution_failed", "submission_failed"])
def test_aborted_borrowed_reset_keeps_the_lease_and_owes_repair(plain_lease, reason):
    conn, lease = plain_lease
    begun = _begin("reset")
    assert begun.primary_success, begun.error
    contract = begun.result_payload["execution"]

    aborted = _abort(contract, reason)

    assert aborted.primary_success, aborted.error
    assert aborted.result_payload["released"] is False
    _assert_held(conn, lease)
    receipt = recorded_test_machine_operation(
        conn,
        test_machine=MACHINE,
        operation="reset",
        lease_id=lease.id,
        contract_digest=contract["contract_digest"],
    )
    assert receipt["error_code"] == "machine_needs_repair"
    again = _begin("reset")
    assert again.primary_success, again.error


def test_failed_borrowed_reset_keeps_the_lease(plain_lease):
    conn, lease = plain_lease
    begun = _begin("reset")
    contract = begun.result_payload["execution"]
    failed = handle_operation_submit(
        operation_request(
            {
                "project": "yoke",
                "operation": "reset",
                "lease_id": lease.id,
                "contract_digest": contract["contract_digest"],
                "status": "error",
                "error_code": "host_operation_failed",
                "checks": [{"name": contract["baselines"][0], "ok": False}],
            }
        )
    )
    assert failed.primary_success, failed.error
    assert failed.result_payload["status"] == "error"
    _assert_held(conn, lease)


def test_another_sessions_lease_still_refuses_with_the_in_use_message(plain_lease):
    conn, lease = plain_lease
    seed_qa_session(conn, "other-session")
    conn.commit()
    other = ActorContext(actor_id="1", session_id="other-session")
    for operation in ("reset", "verify"):
        refused = _begin(operation, other)
        assert not refused.primary_success
        assert "in use by another execution" in refused.error.message
        assert f"held by session {ACTOR.session_id}" in refused.error.message
    _assert_held(conn, lease)


def test_same_session_different_actor_refuses_as_a_conflicting_lease(plain_lease):
    conn, lease = plain_lease
    refused = _begin("reset", ActorContext(actor_id="2", session_id=ACTOR.session_id))
    assert not refused.primary_success
    assert "a different actor owns it" in refused.error.message
    assert "in use by another execution" not in refused.error.message
    _assert_held(conn, lease)


def test_operation_without_a_lease_still_takes_and_releases_its_own(
    test_db, tmp_path, monkeypatch
):
    configure_test_machine(test_db, tmp_path, monkeypatch)
    register_host_control_factory(lambda _material: FakeHostControl())
    try:
        contract, _, _ = _run("reset")
    finally:
        clear_host_control_factory()
    assert not get_claim(test_db, contract["lease_id"]).is_active


def test_abort_after_a_landed_submit_keeps_the_lease_and_its_receipt(plain_lease):
    conn, lease = plain_lease
    reset, _, accepted = _run("reset")

    aborted = _abort(reset, "submission_failed")

    assert aborted.primary_success, aborted.error
    assert aborted.result_payload["released"] is False
    _assert_held(conn, lease)
    receipt = recorded_test_machine_operation(
        conn,
        test_machine=MACHINE,
        operation="reset",
        lease_id=lease.id,
        contract_digest=reset["contract_digest"],
    )
    assert receipt["status"] == accepted["status"] == "verified"
    assert receipt["error_code"] is None
