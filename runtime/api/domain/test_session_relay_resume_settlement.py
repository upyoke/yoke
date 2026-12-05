"""Terminal settlement of a detached resume the relay already reported running."""

from __future__ import annotations

import json

import pytest

from yoke_contracts.session_control.resume import (
    RESUME_EXITED_NONZERO_RESULT,
    RESUMED_COMPLETED_RESULT,
    RESUMED_RUNNING_RESULT,
)
from yoke_contracts.session_control.wake_delivery import WAKE_DELIVERED_RESULT
from yoke_core.domain.session_relay import claim_relay_job, report_relay_job
from yoke_core.domain.session_relay_types import SessionRelayError
from yoke_core.domain.session_wake_process_absence import NATIVE_PROCESS_GONE
from runtime.api.domain.session_relay_test_support import (
    RELAY_ID,
    _add_wake_recipient,
    _clock,
    _connection,
    _heartbeat,
)


SPAWNED_AT = "2026-08-22T12:00:05.000000Z"
# Long past the batch horizon the spawn was leased under: a resumed turn runs
# for minutes, which is the whole reason its outcome arrives on a later poll.
SETTLED_AT = "2026-08-22T12:40:00.000000Z"
NEXT_MESSAGE_AT = "2026-08-22T12:45:00.000000Z"


def _spawned(conn):
    claimed = claim_relay_job(conn, _heartbeat(), wait_seconds=0, now_provider=_clock())
    job = claimed.jobs[0]
    report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUMED_RUNNING_RESULT,
        adapter_revision="claude-native-v3",
        evidence={"native_pid": 96192},
        now=SPAWNED_AT,
    )
    return job


def _attempt(conn, attempt_id: str):
    return conn.execute(
        "SELECT completed_at,result_code,adapter_revision,evidence "
        "FROM session_message_attempts WHERE attempt_id=?",
        (attempt_id,),
    ).fetchone()


def test_a_running_resume_settles_after_its_batch_drained() -> None:
    conn = _connection()
    _add_wake_recipient(conn)
    job = _spawned(conn)
    assert _attempt(conn, job.job_id)[0] is None

    settled = report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUME_EXITED_NONZERO_RESULT,
        adapter_revision=None,
        evidence={"exit_code": 3, "native_error_step": "resume"},
        now=SETTLED_AT,
    )

    assert settled["result_code"] == RESUME_EXITED_NONZERO_RESULT
    completed_at, result_code, adapter_revision, evidence = _attempt(conn, job.job_id)
    assert completed_at == SETTLED_AT
    assert result_code == RESUME_EXITED_NONZERO_RESULT
    # A settlement report names no adapter; the spawn's revision must survive.
    assert adapter_revision == "claude-native-v3"
    stored = json.loads(evidence)
    assert stored["exit_code"] == 3
    assert stored["native_error_step"] == "resume"
    assert stored["native_pid"] == 96192


def test_a_settled_resume_refuses_a_second_conflicting_outcome() -> None:
    conn = _connection()
    _add_wake_recipient(conn)
    job = _spawned(conn)
    report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUME_EXITED_NONZERO_RESULT,
        adapter_revision=None,
        evidence={"exit_code": 3},
        now=SETTLED_AT,
    )

    repeated = report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUME_EXITED_NONZERO_RESULT,
        adapter_revision=None,
        evidence={"exit_code": 3},
        now="2026-08-22T12:41:00.000000Z",
    )
    with pytest.raises(SessionRelayError) as conflict:
        report_relay_job(
            conn,
            actor_id=1,
            relay_id=RELAY_ID,
            job_kind="wake",
            job_id=job.job_id,
            lease_id=job.lease_id,
            result_code="accepted",
            adapter_revision=None,
            now="2026-08-22T12:42:00.000000Z",
        )

    assert repeated["result_code"] == RESUME_EXITED_NONZERO_RESULT
    assert conflict.value.code == "report_conflict"


def test_a_settlement_still_needs_the_lease_the_attempt_was_started_under() -> None:
    conn = _connection()
    _add_wake_recipient(conn)
    job = _spawned(conn)

    with pytest.raises(SessionRelayError) as mismatch:
        report_relay_job(
            conn,
            actor_id=1,
            relay_id=RELAY_ID,
            job_kind="wake",
            job_id=job.job_id,
            lease_id="a-lease-this-relay-never-held",
            result_code=RESUME_EXITED_NONZERO_RESULT,
            adapter_revision=None,
            now=SETTLED_AT,
        )

    assert mismatch.value.code == "lease_mismatch"
    assert _attempt(conn, job.job_id)[1] == RESUMED_RUNNING_RESULT


def test_a_delivered_wake_absorbs_a_later_native_exit() -> None:
    conn = _connection()
    _add_wake_recipient(conn)
    job = _spawned(conn)
    conn.execute(
        "UPDATE session_message_attempts SET completed_at=?, result_code=? "
        "WHERE attempt_id=?",
        ("2026-08-22T12:01:00.000000Z", WAKE_DELIVERED_RESULT, job.job_id),
    )
    conn.commit()

    settled = report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUME_EXITED_NONZERO_RESULT,
        adapter_revision=None,
        evidence={
            "exit_code": 143,
            "native_pid": 96192,
            "process_start_time": "Mon Aug 24 08:00:00 2026",
            "native_exit_at": SETTLED_AT,
        },
        now=SETTLED_AT,
    )

    assert settled["result_code"] == WAKE_DELIVERED_RESULT
    _completed_at, result_code, _revision, evidence = _attempt(conn, job.job_id)
    assert result_code == WAKE_DELIVERED_RESULT
    stored = json.loads(evidence)
    assert stored["exit_code"] == 143
    assert stored["native_pid"] == 96192
    gone = conn.execute(
        "SELECT native_process_gone_at, native_process_gone_evidence "
        "FROM harness_sessions WHERE session_id='target'"
    ).fetchone()
    assert gone[0]
    payload = json.loads(gone[1])
    assert payload["pids"] == [96192]
    assert payload["exit_code"] == 143


def _second_message(conn, at: str) -> None:
    conn.execute(
        "INSERT INTO session_messages (message_id,sender_actor_id,body,body_sha256,"
        "selector_snapshot,created_at,expires_at) VALUES ('message-2',1,'next',"
        "'sha256:next','{}',?,'2026-08-23T12:00:00.000000Z')",
        (at,),
    )
    conn.execute(
        "INSERT INTO session_message_recipients (message_id,session_id,project_id,"
        "resolution_evidence,routing_snapshot,executor_surface,executor_version,"
        "machine_id,state,created_at,wake_after) SELECT 'message-2',session_id,"
        "project_id,'{}','{}',executor_surface,executor_version,machine_id,'pending',"
        "?,? FROM session_message_recipients WHERE message_id='message-1'",
        (at, at),
    )
    conn.commit()


def test_a_wake_exit_reported_before_delivery_still_records_the_death() -> None:
    """A short turn exits before the claim marks it delivered (item QA 72038)."""
    conn = _connection()
    _add_wake_recipient(conn)
    # A live session waiting between turns, as a relay-launched one is.
    conn.execute("UPDATE harness_sessions SET ended_at=NULL WHERE session_id='target'")
    conn.commit()
    job = _spawned(conn)

    report_relay_job(
        conn,
        actor_id=1,
        relay_id=RELAY_ID,
        job_kind="wake",
        job_id=job.job_id,
        lease_id=job.lease_id,
        result_code=RESUMED_COMPLETED_RESULT,
        adapter_revision=None,
        evidence={
            "exit_code": 0,
            "native_pid": 96192,
            "process_start_time": "Mon Aug 24 08:00:00 2026",
        },
        now=SETTLED_AT,
    )

    assert _attempt(conn, job.job_id)[1] == RESUMED_COMPLETED_RESULT
    gone = conn.execute(
        "SELECT native_process_gone_at, native_process_gone_evidence "
        "FROM harness_sessions WHERE session_id='target'"
    ).fetchone()
    assert gone[0]
    payload = json.loads(gone[1])
    assert payload["pids"] == [96192]
    assert payload["exit_code"] == 0

    # Once the claim settles that wake delivered, the next message wakes on
    # the recorded death right away, not on a starved hook route later.
    conn.execute(
        "UPDATE session_message_attempts SET completed_at=?, result_code=? "
        "WHERE attempt_id=?",
        (SETTLED_AT, WAKE_DELIVERED_RESULT, job.job_id),
    )
    conn.execute(
        "UPDATE session_message_recipients SET state='acknowledged' "
        "WHERE message_id='message-1'"
    )
    conn.commit()
    _second_message(conn, NEXT_MESSAGE_AT)
    claimed = claim_relay_job(
        conn, _heartbeat(), wait_seconds=0, now_provider=_clock(NEXT_MESSAGE_AT)
    )

    assert [job.job_kind for job in claimed.jobs] == ["wake"]
    escalation = conn.execute(
        "SELECT wake_escalation FROM session_message_recipients "
        "WHERE message_id='message-2'"
    ).fetchone()[0]
    assert escalation == NATIVE_PROCESS_GONE
