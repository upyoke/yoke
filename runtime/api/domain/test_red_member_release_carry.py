"""A red member stays in its run; the next release carries it and its QA."""

from types import SimpleNamespace

from runtime.api.domain.deployment_run_member_removal_test_support import (
    ITEM,
    RUN,
    _red_member,
    _still_member,
)
from runtime.api.domain.deployment_run_target_takeover_test_support import (
    NEW,
    OLD,
    PASSED,
    WAITING,
    _contains,
    _members,
    _seed_new,
    _seed_old,
    _take_over,
)
from runtime.api.fixtures.carried_release_candidate import (
    record_landing_receipt,
    release_repository,
    serve_repository,
)
from runtime.api.fixtures.deployment_run_driver_fixture import DRIVER_SESSION
from runtime.api.fixtures.deployment_scoped_qa_run_fixture import record_case_verdict
from yoke_core.domain.deployment_member_candidate_release import (
    release_replaced_members,
)
from yoke_core.domain.deployment_qa_failure_handoff import notify_member_qa_failure
from yoke_core.domain.deployment_qa_run_acceptance import pinned_stages
from yoke_core.domain.deployment_qa_stage_dispatch import (
    materialize_and_gate_deployment_qa_stage,
)
from yoke_core.domain.deployment_qa_stage_gate import deployment_qa_stage_status
from yoke_core.domain.deployment_qa_stage_settlement import settle_subject
from yoke_core.domain.deployment_run_member_removal import REPLACED_REASON
from yoke_core.domain.deployment_run_membership_removals import membership_removals
from yoke_core.domain.deployment_run_set_aside_qa import adopt_set_aside_qa
from yoke_core.domain.qa_plan_execution_begin import begin_plan_execution
from yoke_core.domain.qa_plan_execution_store import select_plan_execution

SUCCESSOR = "run-remove-red-successor"


def _rework_landed_after_freeze(conn, tmp_path, monkeypatch):
    """ITEM failed item QA and its rework merged outside the frozen lineage."""
    requirement = _red_member(conn)
    repo, frozen, correction = release_repository(tmp_path, "failed QA")
    serve_repository(monkeypatch, repo)
    conn.execute(
        "UPDATE deployment_runs SET release_lineage=%s WHERE id=%s", (frozen, RUN)
    )
    record_landing_receipt(conn, ITEM, branch="correction", tip=correction)
    conn.commit()
    return requirement


def _open(conn, requirement):
    return conn.execute(
        "SELECT deployment_run_id,retracted_at,waived_at FROM qa_requirements "
        "WHERE id=%s",
        (requirement,),
    ).fetchone()


def test_failure_handoff_keeps_reworked_red_member_and_its_qa(
    test_db, tmp_path, monkeypatch
):
    requirement = _rework_landed_after_freeze(test_db, tmp_path, monkeypatch)
    status = deployment_qa_stage_status(
        test_db, run_id=RUN, stage_name="item-qa", member_item_id=ITEM
    )
    assert status["outcome"] == "blocked"
    notify_member_qa_failure(
        test_db, run_id=RUN, stage="item-qa", item_id=ITEM, status=status
    )
    assert _still_member(test_db)
    assert not membership_removals(test_db, RUN)
    row = _open(test_db, requirement)
    assert row["retracted_at"] is None and row["waived_at"] is None


def test_dispatch_and_settlement_leave_the_red_member_holding_the_run(
    test_db, tmp_path, monkeypatch
):
    _rework_landed_after_freeze(test_db, tmp_path, monkeypatch)
    stage = pinned_stages(test_db, RUN)[-1]
    materialize_and_gate_deployment_qa_stage(test_db, stage, run_id=RUN)
    assert _still_member(test_db)
    calls = []
    monkeypatch.setattr(
        "yoke_core.domain.deployment_run_auto_completion.continue_after_settlement",
        lambda conn, run_id, **kw: (
            calls.append(run_id) or SimpleNamespace(completed=True)
        ),
    )
    status = settle_subject(test_db, run_id=RUN, stage="item-qa", member=ITEM)
    assert status["outcome"] == "blocked"
    # The run waits at item QA for a takeover; it never continues past a red member.
    assert calls == [] and _still_member(test_db)
    status_row = test_db.execute(
        "SELECT status,current_stage FROM deployment_runs WHERE id=%s", (RUN,)
    ).fetchone()
    assert status_row["status"] == "executing"


def test_takeover_carries_red_member_execution_and_passed_requirements(
    test_db, monkeypatch
):
    cases = _seed_old(test_db, run_qa=False)
    execution = begin_plan_execution(
        test_db,
        deployment_run_id=OLD,
        deployment_stage="item-qa",
        deployment_member_item_id=WAITING,
        actor_id="1",
        session_id=DRIVER_SESSION,
    )
    record_case_verdict(test_db, cases[WAITING], "fail", evidence=True)
    settle_subject(test_db, run_id=OLD, stage="item-qa", member=WAITING)
    assert _members(test_db, OLD) == {PASSED, WAITING}
    before = select_plan_execution(test_db, execution["id"], lock=False)
    _seed_new(test_db)
    _contains(monkeypatch)
    assert _take_over(test_db) == OLD
    assert _members(test_db, NEW) == {PASSED, WAITING}
    assert select_plan_execution(test_db, execution["id"], lock=False) == {
        **before,
        "deployment_run_id": NEW,
    }
    for member in (PASSED, WAITING):
        row = _open(test_db, cases[member])
        assert row["deployment_run_id"] == NEW and row["retracted_at"] is None
    passed = test_db.execute(
        "SELECT verdict FROM qa_runs WHERE qa_requirement_id=%s ORDER BY id DESC",
        (cases[PASSED],),
    ).fetchone()
    assert passed["verdict"] == "pass"


def test_replaced_member_keeps_its_qa_for_the_next_enrolling_run(
    test_db, tmp_path, monkeypatch
):
    requirement = _rework_landed_after_freeze(test_db, tmp_path, monkeypatch)
    released = release_replaced_members(test_db, RUN, [{"item_id": ITEM}])
    assert len(released) == 1 and not _still_member(test_db)
    (removal,) = membership_removals(test_db, RUN)
    assert removal["reason"] == REPLACED_REASON
    row = _open(test_db, requirement)
    assert row["deployment_run_id"] == RUN and row["retracted_at"] is None
    test_db.execute(
        "INSERT INTO deployment_runs(id,project_id,flow,target_tier,"
        "target_environment_id,release_lineage,status,created_at) "
        "SELECT %s,project_id,flow,target_tier,target_environment_id,"
        "release_lineage,'created',created_at FROM deployment_runs WHERE id=%s",
        (SUCCESSOR, RUN),
    )
    adopt_set_aside_qa(test_db, SUCCESSOR, [ITEM])
    test_db.commit()
    assert _open(test_db, requirement)["deployment_run_id"] == SUCCESSOR
