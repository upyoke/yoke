"""A standalone rerun takes over the open copies its ended runs left behind.

The ended run's unsettled copy points at the rerun's copy, so it no longer
counts as open; its recorded attempts stay as history. Rows of a live run,
rows that passed, and copies outside standalone runs are never linked.
"""

from __future__ import annotations

import pytest

from runtime.api.domain.qa_plan_standalone_execution_test_support import (
    SHA,
    _begin,
    _plan,
)
from runtime.api.fixtures.backlog_qa_inserts import insert_qa_run
from runtime.api.fixtures.pg_testdb import test_database
from yoke_core.domain.qa_obligation_settlement import obligation_settled
from yoke_core.domain.qa_plan_execution_state import finish_plan_execution
from yoke_core.domain.qa_requirement_waive_liveness import (
    RequirementNotLiveError,
    require_live_for_waiver,
)
from yoke_core.domain.qa_standalone_execution import begin_standalone_execution


def _row(conn, requirement_id):
    return dict(
        conn.execute(
            "SELECT * FROM qa_requirements WHERE id=%s", (requirement_id,)
        ).fetchone()
    )


def _ids(execution):
    return {case["case_key"]: case["requirement_id"] for case in execution["roster"]}


def _ended(conn, **kwargs):
    execution = _begin(conn, **kwargs)
    finish_plan_execution(conn, execution, state="aborted", reason="manual-abort")
    conn.commit()
    return execution


def test_rerun_replaces_the_ended_runs_open_copy_and_keeps_its_fail():
    with test_database() as conn:
        _plan(conn)
        old = _ids(_ended(conn))
        insert_qa_run(conn, qa_requirement_id=old["first"], verdict="fail")
        new = _ids(_begin(conn))
        for key in ("first", "later"):
            row = _row(conn, old[key])
            assert row["replacement_requirement_id"] == new[key]
            assert obligation_settled(row)
            assert not obligation_settled(_row(conn, new[key]))
        verdicts = conn.execute(
            "SELECT verdict FROM qa_runs WHERE qa_requirement_id=%s",
            (old["first"],),
        ).fetchall()
        assert [row["verdict"] for row in verdicts] == ["fail"]
        with pytest.raises(RequirementNotLiveError) as refused:
            require_live_for_waiver(conn, old["first"])
        assert str(refused.value).startswith("requirement_not_live:")
        assert f"--requirement-id {new['first']}" in str(refused.value)


def test_every_ended_copy_points_at_the_newest_rerun():
    with test_database() as conn:
        _plan(conn)
        first = _ids(_ended(conn))
        second = _ids(_ended(conn))
        newest = _ids(_begin(conn))
        assert (
            _row(conn, first["first"])["replacement_requirement_id"] == second["first"]
        )
        assert (
            _row(conn, second["first"])["replacement_requirement_id"] == newest["first"]
        )


def test_a_passed_copy_is_never_replaced():
    with test_database() as conn:
        _plan(conn)
        old = _ids(_ended(conn))
        insert_qa_run(conn, qa_requirement_id=old["first"], verdict="pass")
        new = _ids(_begin(conn))
        assert _row(conn, old["first"])["replacement_requirement_id"] is None
        assert _row(conn, old["later"])["replacement_requirement_id"] == new["later"]


def test_a_live_runs_copy_of_the_same_case_is_untouched_until_it_ends():
    with test_database() as conn:
        from yoke_core.domain.qa_standalone_partitions import standalone_partition_views
        from yoke_core.domain.qa_standalone_rerun_replacement import (
            replace_ended_copies,
        )

        plan = _plan(conn)
        first, _later = standalone_partition_views(
            conn, plan["id"], source_revision=SHA
        )
        sibling = begin_standalone_execution(
            conn,
            plan="manual-proof",
            project="yoke",
            actor_id="7",
            session_id="other-owner",
            source_revision=SHA,
            checkout_path="/tmp/manual-proof",
            partition=first.partition.key,
        )
        conn.commit()
        live_state = sibling["state"]
        sibling_row = _ids(sibling)["first"]
        _set_state(conn, sibling["id"], "aborted")
        new = _ids(_begin(conn, partition=first.partition.key))["first"]
        # Put the sibling back live, as if it were still walking beside the rerun.
        conn.execute(
            "UPDATE qa_requirements SET replacement_requirement_id=NULL WHERE id=%s",
            (sibling_row,),
        )
        _set_state(conn, sibling["id"], live_state)
        assert replace_ended_copies(conn, new) == []
        assert _row(conn, sibling_row)["replacement_requirement_id"] is None
        _set_state(conn, sibling["id"], "aborted")
        assert replace_ended_copies(conn, new) == [sibling_row]
        assert _row(conn, sibling_row)["replacement_requirement_id"] == new


def _set_state(conn, execution_id, state):
    conn.execute(
        "UPDATE qa_plan_executions SET state=%s WHERE id=%s", (state, execution_id)
    )
    conn.commit()


def test_scope_lock_is_taken_before_any_row_lock(monkeypatch):
    from yoke_core.domain import qa_standalone_rerun_replacement as rerun

    calls = []
    monkeypatch.setattr(
        rerun, "lock_requirement_scope", lambda _c, rid: calls.append(("scope", rid))
    )
    monkeypatch.setattr(
        rerun,
        "query_rows",
        lambda _c, sql, _p: calls.append(("rows", "FOR UPDATE" in sql)) or [{"id": 4}],
    )
    monkeypatch.setattr(
        rerun, "point_at_replacement", lambda _c, old, new: calls.append(("link", old))
    )
    monkeypatch.setattr(rerun, "settled_obligation_sql", lambda *_a: "FALSE")
    assert rerun.replace_ended_copies(object(), 9) == [4]
    assert calls == [("scope", 9), ("rows", True), ("link", 4)]


def test_copies_outside_standalone_runs_are_never_linked():
    with test_database() as conn:
        _plan(conn)
        from runtime.api.fixtures.backlog_inserts import insert_item

        insert_item(conn, id=9871, project_sequence=9871, workflow_id="dash")
        old = _ids(_ended(conn))
        cloned = conn.execute(
            "INSERT INTO qa_requirements(item_id, plan_id, plan_case_key, qa_phase, "
            "host_baseline, execution_target_json, execution_target_digest, "
            "target_env, qa_kind, method_id, blocking_mode, created_at) "
            "SELECT 9871, plan_id, plan_case_key, qa_phase, host_baseline, "
            "execution_target_json, execution_target_digest, target_env, qa_kind, "
            "method_id, blocking_mode, created_at FROM qa_requirements WHERE id=%s "
            "RETURNING id",
            (old["first"],),
        ).fetchone()["id"]
        conn.commit()
        new = _ids(_begin(conn))
        assert _row(conn, old["first"])["replacement_requirement_id"] == new["first"]
        assert _row(conn, cloned)["replacement_requirement_id"] is None


def test_a_passing_rerun_supersedes_the_replaced_copy():
    with test_database() as conn:
        from yoke_core.domain.qa_requirement_pass_currency import (
            stamp_executed_method_config,
        )
        from yoke_core.domain.qa_run_verdict_record import insert_qa_run as record

        _plan(conn)
        old = _ids(_ended(conn))
        new = _ids(_begin(conn))
        live = _row(conn, new["first"])
        record(
            conn,
            qa_requirement_id=new["first"],
            performed_by="agent",
            qa_kind="plan_case",
            verdict="pass",
            raw_result=stamp_executed_method_config(
                None, live["method_config"], conn=conn, requirement_id=new["first"]
            ),
            started_at="2026-12-04T00:00:00Z",
            completed_at="2026-12-04T00:00:01Z",
            created_at="2026-12-04T00:00:00Z",
        )
        conn.commit()
        assert _row(conn, old["first"])["superseded_by_requirement_id"] == new["first"]
        recorded = conn.execute(
            "SELECT verdict FROM qa_runs WHERE qa_requirement_id=%s", (new["first"],)
        ).fetchall()
        assert [r["verdict"] for r in recorded] == ["pass"]
