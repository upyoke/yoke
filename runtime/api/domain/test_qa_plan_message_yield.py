"""A plan run yields to messages between cases and resumes where it stopped."""

from __future__ import annotations

import json
from argparse import Namespace

import pytest

from runtime.api.domain.machine_qa_host_test_support import (
    TEST_MACHINE_SETTINGS,
    configure_test_machine,
)
from runtime.api.domain.machine_qa_session_seed import seed_qa_session
from runtime.api.domain.qa_plan_checkin_recovery_test_support import _response
from runtime.api.domain.qa_plan_execution_authority_test_support import (
    _materialize_two_cases,
)
from yoke_contracts.api.function_call import (
    ActorContext,
    FunctionCallRequest,
    TargetRef,
)
from yoke_core.domain import (
    qa_composed_dispatch,
    qa_plan_execution,
    qa_plan_execution_cli,
    session_message_delivery,
)
from yoke_core.domain.coordination_claims import acquire, get_claim
from yoke_core.domain.handlers import qa_plan_execution as handlers
from yoke_core.domain.handlers.qa_plan_execution_reentry import (
    handle_execution_reentry,
)
from yoke_core.domain.project_identity import render_item_ref
from yoke_core.domain.qa_plan_execution_checkin import QaPlanCommunicationUnknown
from yoke_core.domain.qa_plan_execution_result_state import QaPlanExecutionError
from yoke_core.domain.qa_plan_execution_state import (
    begin_plan_execution,
    set_plan_machine_lease,
)
from yoke_core.domain.qa_plan_execution_store import plan_execution_view
from yoke_core.domain.qa_plan_message_yield import (
    pause_for_messages,
    resume_arguments,
)
from yoke_core.domain.watch_message_yield import MESSAGE_YIELD_ENV
from yoke_core.domain.work_claim_targets import make_qa_admission_target

SINCE = "2026-01-01T00:00:00.000000Z"
ACTOR = ActorContext(actor_id="1", session_id="message-yield-walker")


class _Walk:
    """Drive the real handlers with a message that is always waiting."""

    def __init__(self, conn, tmp_path, monkeypatch):
        configure_test_machine(conn, tmp_path, monkeypatch)
        seed_qa_session(conn, ACTOR.session_id, actor_id=1)
        self.requirements = _materialize_two_cases(conn, item_id=4401)
        self.execution = begin_plan_execution(
            conn,
            item_id=4401,
            transition_id="implemented",
            actor_id=ACTOR.actor_id,
            session_id=ACTOR.session_id,
        )
        self.lease = acquire(
            conn,
            make_qa_admission_target(TEST_MACHINE_SETTINGS["resource_name"]),
            ACTOR.session_id,
        )
        set_plan_machine_lease(conn, self.execution, lease_id=self.lease.id)
        self.view = plan_execution_view(conn, self.execution)
        self.public_ref = render_item_ref(conn, 4401)
        conn.commit()
        self.conn = conn
        self.cases, self.calls, self.check_ins = [], [], []
        self.held_leases = []
        monkeypatch.setattr(qa_composed_dispatch, "call_qa_function", self._call)
        monkeypatch.setattr(
            session_message_delivery, "deliverable_message_count", lambda *a, **k: 1
        )
        monkeypatch.setattr(
            "yoke_core.domain.qa_case_execution.execute_case_context", self._case
        )

    def _case(self, case, **_kwargs):
        self.cases.append(case["requirement_id"])
        self.held_leases.append(
            self.conn.execute(
                "SELECT test_machine_lease_id FROM qa_plan_executions"
            ).fetchone()[0]
        )
        return {"requirement_id": case["requirement_id"], "verdict": "pass"}

    def _call(self, **kwargs):
        function = kwargs["function_id"]
        self.calls.append(function)
        if function == "qa.requirement.list":
            return _response(kwargs, result={"rows": []})
        if function == "qa.plan_execution.begin":
            return _response(kwargs, result=self.view)
        if function == "qa.plan_review.begin":
            return _response(kwargs)
        if function == "qa.plan_execution.heartbeat":
            self.check_ins.append(kwargs["payload"])
        handler = {
            "qa.plan_execution.heartbeat": handlers.handle_plan_execution_heartbeat,
            "qa.plan_execution.pause": handle_execution_reentry,
            "qa.plan_execution.resume": handle_execution_reentry,
            "qa.plan_execution.advance": handlers.handle_plan_execution_advance,
            "qa.plan_execution.complete": handlers.handle_plan_execution_complete,
        }[function]
        outcome = handler(
            FunctionCallRequest(
                function=function,
                actor=ACTOR,
                target=TargetRef(kind="item", item_id=4401),
                payload=kwargs["payload"],
            )
        )
        assert outcome.primary_success, outcome.error
        return _response(kwargs, result=outcome.result_payload)

    def run(self, **kwargs):
        return qa_plan_execution.execute_plan(
            public_ref=self.public_ref,
            transition_id="implemented",
            actor=ACTOR,
            **kwargs,
        )


@pytest.fixture
def walk(test_db, tmp_path, monkeypatch):
    return _Walk(test_db, tmp_path, monkeypatch)


def test_a_message_yields_after_case_one_and_resumes_at_case_two(
    walk, test_db, monkeypatch
) -> None:
    monkeypatch.setenv(MESSAGE_YIELD_ENV, SINCE)
    yielded = walk.run()
    first, second = walk.requirements
    assert yielded["state"] == "message_pending"
    assert yielded["deliverable_messages"] == 1
    assert yielded["cursor_ordinal"] == 1
    assert walk.cases == [first]
    # Only the check-in after a recorded case asks for the count.
    assert [entry.get("messages_since") for entry in walk.check_ins] == [None, SINCE]
    assert "qa.plan_execution.abort" not in walk.calls
    assert get_claim(test_db, walk.lease.id).is_active

    # A message still waiting does not stop the resumed run before it works.
    monkeypatch.setenv(MESSAGE_YIELD_ENV, SINCE)
    resumed = walk.run(resume_execution_id=walk.execution["id"])
    assert resumed["state"] == "passed"
    assert resumed["execution_id"] == yielded["execution_id"]
    assert walk.cases == [first, second]
    assert walk.held_leases == [walk.lease.id, walk.lease.id]
    count = test_db.execute("SELECT COUNT(*) FROM qa_plan_executions").fetchone()[0]
    assert count == 1


@pytest.mark.parametrize("case", ["no-watch", "older-server"])
def test_the_plan_runs_through_without_a_gate_or_a_counting_server(
    walk, monkeypatch, case
) -> None:
    if case == "older-server":
        monkeypatch.setenv(MESSAGE_YIELD_ENV, SINCE)
        walk.view.pop("checkin_counts_messages")
    result = walk.run()
    assert result["state"] == "passed"
    assert walk.cases == walk.requirements
    # An older server refuses an unknown check-in field, so none is sent.
    assert all("messages_since" not in entry for entry in walk.check_ins)


def _pause(call):
    return pause_for_messages(
        1,
        call=call,
        execution={"execution_id": "E"},
        target=None,
        actor=None,
        cursor=1,
        results=[],
    )


def test_a_refused_pause_runs_the_next_case_and_an_unknown_one_stops(capsys) -> None:
    def refuse(**_kwargs):
        raise QaPlanExecutionError("qa_checkin_busy: later")

    assert _pause(refuse) is None
    assert "qa_checkin_busy" in capsys.readouterr().err

    def lose(**kwargs):
        raise QaPlanCommunicationUnknown(
            function_id=kwargs["function_id"], request_id="r", attempts=[]
        )

    with pytest.raises(QaPlanCommunicationUnknown):
        _pause(lose)


@pytest.mark.parametrize(
    ("argv", "kept"),
    [
        (
            ["--item", "X", "--transition", "t", "--partition", "P"]
            + ["--expected-sha", "S"],
            ["--item", "X", "--transition", "t", "--expected-sha", "S"],
        ),
        (
            ["--deployment-run-id", "R", "--stage", "qa", "--plan", "P"]
            + ["--project", "J", "--test-machine", "M"],
            ["--plan", "P", "--project", "J"],
        ),
        (
            ["--item", "X", "--deployment-run-id", "R", "--stage", "qa"],
            ["--item", "X", "--stage", "qa"],
        ),
    ],
)
def test_the_cli_exits_75_with_arguments_its_own_parser_accepts(
    monkeypatch, capsys, argv, kept
) -> None:
    seen = []

    def execute(**kwargs):
        seen.append(kwargs)
        return {"execution_id": "E", "state": "message_pending", "results": []}

    monkeypatch.setattr(qa_plan_execution_cli, "execute_plan", execute)
    assert qa_plan_execution_cli.run(argv) == 75
    resume = json.loads(capsys.readouterr().out)["resume_args"]
    assert resume == [*kept, "--resume-execution-id", "E"]
    assert qa_plan_execution_cli.run(resume) == 75
    assert seen[-1]["resume_execution_id"] == "E"


def test_resume_arguments_keep_the_source_flags() -> None:
    parsed = Namespace(
        item=None,
        transition=None,
        stage=None,
        plan="P",
        project="J",
        base_url="",
        expected_branch="b",
        expected_sha="s",
        timeout_seconds=60,
        checkout_path="/src",
        session_id=None,
        allow_tree_mismatch=True,
    )
    assert resume_arguments(parsed, "E") == (
        "--plan P --project J --expected-branch b --expected-sha s "
        "--timeout-seconds 60 --checkout-path /src --allow-tree-mismatch "
        "--resume-execution-id E"
    ).split()
