"""A controller without the Test Machine's key stops before the host, unjudged.

The server places a QA walker without knowing which Machine holds a Test
Machine's host-control credential, so the controller checks its own store as
soon as the case names its host. A missing key ends the execution as a
pre-host error: no host call, no product verdict, no custody left behind, and
a relaunch on a credentialed controller begins normally.
"""

from __future__ import annotations

import pytest

from runtime.api.domain.machine_qa_host_test_support import TEST_MACHINE_SETTINGS
from runtime.api.domain.machine_qa_host_unreachable_test_support import (
    ACTOR,
    ITEM_ID,
    MACHINE,
    _begin,
    _plan,
)
from yoke_contracts.machine_config import capability_secret_store as secret_store
from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain import cloud_machine_power, host_control_runner
from yoke_core.domain import machine_qa_plan_case_execution as machine
from yoke_core.domain.coordination_claims import active_claim
from yoke_core.domain.machine_qa_capability import host_claim_target
from yoke_core.domain.qa_plan_execution_abort_reason import (
    CASE_EXECUTION_ERROR_REASON,
    PRE_HOST_ERROR_REASON,
    abort_reason_code,
)
from yoke_core.domain.qa_plan_execution_continuation import continuation_abort_reason
from yoke_core.domain.qa_plan_execution_lifecycle import finish_plan_execution
from yoke_core.domain.qa_plan_execution_state import (
    begin_plan_execution,
    lock_plan_execution,
)

KEY = "ssh_private_key"


class HostContacted(AssertionError):
    """Any outbound host step ran."""


def _forbid_host(monkeypatch):
    def contact(*_args, **_kwargs):
        raise HostContacted("the controller reached for the Test Machine")

    monkeypatch.setattr(machine, "refreshed_case_contract", contact)
    monkeypatch.setattr(host_control_runner, "resolve_contract_host_control", contact)
    monkeypatch.setattr(cloud_machine_power, "power_on", contact)


def _real_begin(monkeypatch, execution, case):
    def dispatch(function_id, **_kwargs):
        assert function_id == "test_machine.plan_case.begin"
        return _begin(execution, case)

    monkeypatch.setattr(machine, "_dispatch", dispatch)


def _run(execution, case, runner=machine.execute_plan_machine_case):
    return runner(case, execution_id=execution["id"], ordinal=0, actor=ACTOR)


def test_missing_key_stops_before_the_host_and_names_the_relaunch(
    test_db, tmp_path, monkeypatch
):
    execution, case = _plan(test_db, tmp_path, monkeypatch)
    secret_store.test_machine_secret_path(MACHINE, KEY).unlink()
    _forbid_host(monkeypatch)
    _real_begin(monkeypatch, execution, case)

    with pytest.raises(machine.MachinePlanCaseDispatchError) as caught:
        _run(execution, case)

    error = caught.value
    assert error.host_contact_possible is False
    assert error.error_code == "host_control_credential_missing"
    text = str(error)
    for named in ("controller ", MACHINE, KEY, "--machine MACHINE_ID", "new attempt"):
        assert named in text
    assert "top-secret" not in text
    reason = continuation_abort_reason(execution, error)
    assert abort_reason_code(reason) == PRE_HOST_ERROR_REASON

    finish_plan_execution(
        test_db,
        lock_plan_execution(test_db, str(execution["id"])),
        state="aborted",
        reason=reason,
    )
    run = test_db.execute(
        "SELECT verdict,case_outcome,execution_status,capture_degraded_reason "
        "FROM qa_runs WHERE qa_requirement_id=%s",
        (int(case["requirement_id"]),),
    ).fetchall()
    assert [dict(row) for row in run] == [
        {
            "verdict": None,
            "case_outcome": "blocked_on_precondition",
            "execution_status": "capture_failed",
            "capture_degraded_reason": "host_control_credential_missing",
        }
    ]
    assert active_claim(test_db, host_claim_target(MACHINE)) is None

    # The replacement on a controller holding the key begins and reaches the host.
    secret_store.store_test_machine_secret(
        TEST_MACHINE_SETTINGS["resource_name"], KEY, "top-secret"
    )
    replacement = begin_plan_execution(
        test_db,
        item_id=ITEM_ID,
        transition_id="reviewing-implementation",
        actor_id=ACTOR.actor_id,
        session_id=ACTOR.session_id,
    )
    assert replacement["id"] != execution["id"]
    _real_begin(monkeypatch, replacement, replacement["roster"][0])
    with pytest.raises(machine.MachinePlanCaseDispatchError) as reached:
        _run(replacement, replacement["roster"][0])
    assert isinstance(reached.value.__cause__, HostContacted)


def _ready_begin(monkeypatch, settings):
    monkeypatch.setattr(
        machine,
        "_begin",
        lambda *_: {"state": "ready", "execution": {"settings": settings}},
    )


@pytest.mark.parametrize(
    "runner",
    [machine.execute_plan_machine_case, machine.execute_plan_agent_mission_case],
)
def test_both_host_runners_check_the_key_before_golden_refresh(
    tmp_path, monkeypatch, runner
):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    _forbid_host(monkeypatch)
    _ready_begin(monkeypatch, {"resource_name": "keyless-host"})
    case = {"requirement_id": 7, "public_ref": "ITEM-1"}

    with pytest.raises(machine.MachinePlanCaseDispatchError) as caught:
        _run({"id": "x"}, case, runner)
    assert caught.value.host_contact_possible is False
    assert "keyless-host" in str(caught.value)


def test_a_held_key_lets_the_case_reach_golden_refresh(tmp_path, monkeypatch):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    secret_store.store_test_machine_secret("keyed-host", KEY, "top-secret")
    _forbid_host(monkeypatch)
    _ready_begin(monkeypatch, {"resource_name": "keyed-host"})

    with pytest.raises(machine.MachinePlanCaseDispatchError) as caught:
        _run({"id": "x"}, {"requirement_id": 7, "public_ref": "ITEM-1"})
    assert isinstance(caught.value.__cause__, HostContacted)


@pytest.mark.parametrize(
    "phase,reason",
    [
        ("credential_materialization", PRE_HOST_ERROR_REASON),
        ("runner_registration", PRE_HOST_ERROR_REASON),
        ("power", PRE_HOST_ERROR_REASON),
        ("baseline", CASE_EXECUTION_ERROR_REASON),
        ("host_control_setup", CASE_EXECUTION_ERROR_REASON),
    ],
)
def test_only_local_phases_read_as_pre_host(phase, reason):
    error = HostControlLocalError(
        code="some_code", phase=phase, detail="d", recovery_hint="r"
    )
    wrapped = machine._case_failure(error, phase="plan_case_local_execution")
    assert abort_reason_code(continuation_abort_reason({}, wrapped)) == reason


def test_materialization_keeps_the_named_refusal(tmp_path, monkeypatch):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    contract = host_control_runner.TestMachineContract(
        project_id=1, project="p", settings={"resource_name": "keyless-host"}
    )
    with pytest.raises(HostControlLocalError) as caught:
        host_control_runner.materialize_test_machine_contract(contract)
    assert caught.value.code == "host_control_credential_missing"
    assert caught.value.phase == "credential_materialization"
    assert "keyless-host" in str(caught.value)
