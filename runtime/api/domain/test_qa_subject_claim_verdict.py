"""Dispatcher authority for QA recording legs.

A ``qa_subject`` operation is admitted by the calling session's live item
claim, or — once the live claim is gone — by the claim the run bound when
it started. The second path is what lets an hour-long gate record the
verdict it earned after the stale-session sweep reclaimed the first.
"""

from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import patch

from pydantic import BaseModel

from yoke_contracts.api.function_call import (
    ActorContext,
    FunctionCallRequest,
    HandlerOutcome,
    TargetRef,
)
from yoke_core.domain import qa_start_bound_authority as authority
from yoke_core.domain import yoke_function_dispatch as dispatch_module
from yoke_core.domain import yoke_function_dispatch_claims as claims_module
from yoke_core.domain import yoke_function_dispatch_events as events_module
from yoke_core.domain import yoke_function_dispatch_qa_claims as qa_claims_module
from yoke_core.domain.qa_start_bound_authority import PAYLOAD_KEY
from yoke_core.domain.yoke_function_dispatch import dispatch
from yoke_core.domain.yoke_function_registry import (
    register,
    reset_registry_for_tests,
)

_FUNCTION = "qatest.run.add"
_SESSION = "s-1"
_ITEM = 1981
_CLAIM = 7695
_REQUIREMENT = 9168


class _Req(BaseModel):
    execution_claim_id: int | None = None


class _Resp(BaseModel):
    pass


def _handler(_request):
    return HandlerOutcome(result_payload={"status": "ok"}, primary_success=True)


def _request(payload: dict | None = None) -> FunctionCallRequest:
    return FunctionCallRequest(
        function=_FUNCTION,
        actor=ActorContext(actor_id="op", session_id=_SESSION),
        target=TargetRef(kind="qa_requirement", qa_requirement_id=_REQUIREMENT),
        payload=payload or {},
    )


class TestQaRequirementSubject(unittest.TestCase):
    def test_task_review_resolves_to_epic_item(self):
        from yoke_core.domain import db_helpers

        with sqlite3.connect(":memory:") as conn:
            conn.execute(
                "CREATE TABLE qa_requirements (id INTEGER, item_id INTEGER, "
                "deployment_run_id TEXT, deployment_member_item_id INTEGER, "
                "epic_id INTEGER)"
            )
            conn.execute(
                "INSERT INTO qa_requirements VALUES (?, NULL, NULL, NULL, ?)",
                (_REQUIREMENT, _ITEM),
            )
            with patch.object(db_helpers, "connect", return_value=conn):
                subject = qa_claims_module.resolve_qa_requirement_subject(_REQUIREMENT)
        self.assertEqual(subject, (_ITEM, None, None, None))


class TestQaSubjectAuthority(unittest.TestCase):
    def setUp(self) -> None:
        reset_registry_for_tests()
        self._patchers = [
            patch.object(events_module, "emit_event"),
            patch.object(
                dispatch_module, "_idempotency_lookup", lambda *_a, **_k: None
            ),
            patch.dict("os.environ", {"YOKE_SESSION_ID": _SESSION}, clear=False),
            patch.object(
                qa_claims_module,
                "resolve_qa_requirement_subject",
                return_value=(_ITEM, None, None, None),
            ),
        ]
        for p in self._patchers:
            p.start()
        register(
            _FUNCTION,
            _handler,
            _Req,
            _Resp,
            stability="stable",
            owner_module="yoke_core.domain.test_qa_subject_claim_verdict",
            target_kinds=["qa_requirement"],
            side_effects=[],
            emitted_event_names=["FakeEvent"],
            guardrails=[],
            adapter_status="live",
            claim_required_kind="qa_subject",
        )

    def tearDown(self) -> None:
        for p in reversed(self._patchers):
            p.stop()
        reset_registry_for_tests()

    def test_live_claim_admits_the_write(self):
        with patch.object(
            claims_module,
            "who_claims_for_item",
            return_value={"id": _CLAIM, "session_id": _SESSION},
        ):
            response = dispatch(_request())
        self.assertTrue(response.success)

    def test_reclaimed_claim_without_start_bound_authority_is_refused(self):
        with patch.object(claims_module, "who_claims_for_item", return_value=None):
            response = dispatch(_request())
        self.assertFalse(response.success)
        assert response.error is not None
        self.assertEqual(response.error.code, "claim_required")

    def test_reclaimed_claim_with_start_bound_authority_still_records(self):
        # The regression: the sweep released the claim mid-run, and the
        # finished run records its verdict without reacquiring anything.
        released = (_SESSION, _ITEM, "2026-06-01T11:20:00Z")
        with (
            patch.object(claims_module, "who_claims_for_item", return_value=None),
            patch.object(authority, "_claim_row", return_value=released),
            patch.object(authority, "start_bound_claim_grants", return_value=True),
        ):
            response = dispatch(_request({PAYLOAD_KEY: _CLAIM}))
        self.assertTrue(response.success)

    def test_handoff_to_another_session_still_lets_the_run_record(self):
        with (
            patch.object(
                claims_module,
                "who_claims_for_item",
                return_value={"id": 1, "session_id": "s-other"},
            ),
            patch.object(authority, "start_bound_claim_grants", return_value=True),
        ):
            response = dispatch(_request({PAYLOAD_KEY: _CLAIM}))
        self.assertTrue(response.success)

    def test_a_claim_the_session_never_held_is_refused(self):
        with (
            patch.object(claims_module, "who_claims_for_item", return_value=None),
            patch.object(authority, "_claim_row", return_value=("s-other", _ITEM, None)),
        ):
            response = dispatch(_request({PAYLOAD_KEY: _CLAIM}))
        self.assertFalse(response.success)
        assert response.error is not None
        self.assertEqual(response.error.code, "claim_required")



def _standalone_waive(requirement_id: int, source: str = "operator"):
    return FunctionCallRequest(
        function="qa.requirement.waive",
        actor=ActorContext(actor_id="2", session_id="steering-seat"),
        target=TargetRef(kind="qa_requirement", qa_requirement_id=requirement_id),
        payload={"source": source},
    )


def _standalone_case(conn, *, end: bool) -> int:
    from runtime.api.domain.qa_plan_standalone_execution_test_support import (
        _begin,
        _plan,
    )
    from yoke_core.domain.qa_plan_execution_state import finish_plan_execution

    _plan(conn)
    execution = _begin(conn)
    if end:
        finish_plan_execution(conn, execution, state="aborted", reason="ended")
    conn.commit()
    return int(execution["roster"][0]["requirement_id"])


def _verdict(conn, request, *, seat: bool):
    from yoke_core.domain import qa_plan_execution_stop as stop
    from yoke_core.domain.qa_standalone_waiver_authority import (
        standalone_case_verdict,
    )

    with patch.object(stop, "steering_seat_covers", return_value=seat):
        return standalone_case_verdict(
            conn, request, request.target.qa_requirement_id
        )


def test_steering_records_operator_waiver_on_an_ended_standalone_run(test_db):
    requirement_id = _standalone_case(test_db, end=True)
    assert _verdict(test_db, _standalone_waive(requirement_id), seat=True) == (
        True,
        None,
        None,
    )
    allowed, code, message = _verdict(
        test_db, _standalone_waive(requirement_id), seat=False
    )
    assert (allowed, code) == (False, "standalone_execution_owned")
    assert "--source operator --force" in message


def test_live_standalone_run_and_agent_waivers_stay_owned(test_db):
    live = _standalone_case(test_db, end=False)
    allowed, code, message = _verdict(test_db, _standalone_waive(live), seat=True)
    assert (allowed, code) == (False, "standalone_execution_owned")
    assert "live run" in message
    test_db.execute("UPDATE qa_plan_executions SET state='aborted'")
    test_db.commit()
    allowed, code, _message = _verdict(
        test_db, _standalone_waive(live, source="agent"), seat=True
    )
    assert (allowed, code) == (False, "standalone_execution_owned")



def test_a_real_steering_seat_waives_an_ended_standalone_case(test_db):
    from runtime.api.domain.machine_qa_session_seed import seed_qa_session

    requirement_id = _standalone_case(test_db, end=True)
    request = _standalone_waive(requirement_id)
    refused = qa_claims_module.qa_subject_claim_verdict(request)
    assert refused[:2] == (False, "standalone_execution_owned")
    seed_qa_session(test_db, "steering-seat", actor_id=2)
    test_db.execute(
        "INSERT INTO work_claims(session_id,target_kind,scope,claimed_at,last_heartbeat) "
        "VALUES ('steering-seat','steering','{\"project_id\": 1}',now(),now())"
    )
    test_db.commit()
    assert qa_claims_module.qa_subject_claim_verdict(request) == (True, None, None)


if __name__ == "__main__":  # pragma: no cover - direct module run
    unittest.main()
