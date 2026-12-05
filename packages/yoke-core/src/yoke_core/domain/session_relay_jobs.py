"""Atomic launch/wake leasing and result reporting for machine relays."""

from __future__ import annotations

from datetime import datetime
from yoke_contracts.timestamps import parse_instant
from yoke_core.domain.db_helpers import instant_parameter
from typing import Any, Mapping

from yoke_contracts.session_control.wake_instruction import native_wake_instruction
from yoke_contracts.session_control.wake_delivery import (
    WAKE_DEFERRED_RESULTS,
    WAKE_DELIVERY_UNVERIFIED_RESULTS,
    WAKE_REPORT_CODES,
)
from yoke_core.domain.session_broker_wake_adoption import claim_broker_wake_job
from yoke_core.domain.session_relay_evidence import (
    merge_redacted_evidence,
    redacted_evidence_document,
)
from yoke_core.domain.session_relay_wake_claim import (
    claim_wake_attempt,
    wake_candidates,
)
from yoke_core.domain.session_wake_deferral import restore_deferred_wake_budget
from yoke_core.domain.session_model_columns import resume_model_selection
from yoke_core.domain.session_native_process_observation import (
    absorb_completed_wake_report,
    record_settled_wake_exit,
)
from yoke_core.domain.session_relay_job_leases import require_job_lease
from yoke_core.domain.session_relay_storage import (
    clear_relay_batch_when_drained,
    marker,
)
from yoke_core.domain.session_relay_types import (
    LAUNCH_REPORT_CODES as LAUNCH_REPORT_CODES,
    LAUNCH_PROGRESS_CODE as LAUNCH_PROGRESS_CODE,
    RelayHeartbeat,
    RelayJob,
    SessionRelayError,
    WakeMode,
)
from yoke_core.domain.session_relay_private_qualification import (
    authorize_wake_candidate,
)
from yoke_core.domain.session_relay_launch_progress import report_launch_progress
from yoke_core.domain import session_relay_managed_presentation as managed_presentation


def claim_wake_job(
    conn: Any,
    heartbeat: RelayHeartbeat,
    *,
    now: datetime | str,
    broker_only: bool = False,
    broker_lease_id: str | None = None,
    broker_session_id: str | None = None,
) -> RelayJob | None:
    if broker_only:
        return claim_broker_wake_job(
            conn,
            heartbeat,
            now=now,
            broker_lease_id=str(broker_lease_id or ""),
            broker_session_id=str(broker_session_id or ""),
        )
    selected: Mapping[str, Any] | None = None
    execution: tuple[str, str] = ("", "")
    qualification = None
    for row in wake_candidates(conn, heartbeat, now=now):
        authorized, qualification = authorize_wake_candidate(
            conn, row, heartbeat, route="direct"
        )
        if authorized is None:
            continue
        claim = claim_wake_attempt(conn, candidate=row, now=now)
        if claim is not None:
            if (
                row.get("project_id") is None
                and not str(row.get("session_workspace") or "").strip()
            ):
                conn.execute(
                    "UPDATE session_message_attempts SET completed_at="
                    + marker(conn)
                    + ",result_code='session_workspace_unrecorded',evidence="
                    + marker(conn)
                    + " WHERE attempt_id="
                    + marker(conn),
                    (
                        instant_parameter(conn, parse_instant(now)),
                        merge_redacted_evidence(
                            {},
                            {
                                "recovery": "Open a new session from its workspace folder."
                            },
                        ),
                        claim.attempt_id,
                    ),
                )
                conn.commit()
                continue
            selected, execution = row, authorized
            break
    if selected is None:
        return None
    message_id = str(selected["message_id"])
    session_id = str(selected["session_id"])
    if qualification is not None:
        from yoke_core.domain.session_private_route_qualification import (
            consume_qualification_grant,
        )

        consume_qualification_grant(conn, qualification, now=now)
    selection = resume_model_selection(
        conn,
        session_id=session_id,
        surface=execution[0],
    )
    presentation = managed_presentation.managed_session_presentation(
        conn, session_id=session_id, surface=execution[0]
    )
    conn.commit()
    return RelayJob(
        job_kind="wake",
        job_id=claim.attempt_id,
        lease_id=claim.lease_id,
        machine_id=heartbeat.machine_id,
        surface=execution[0],
        surface_version=execution[1],
        project_id=selected.get("project_id"),
        native_instruction=native_wake_instruction(message_id),
        message_id=str(message_id),
        target_session_id=str(session_id),
        target_native_thread_id=str(selected.get("native_thread_id") or "") or None,
        target_workspace=str(selected.get("session_workspace") or "") or None,
        requested_model=selection.model,
        requested_reasoning_effort=selection.reasoning_effort,
        requested_context_window_tokens=selection.context_window_tokens,
        presentation=presentation,
        wake_mode=WakeMode(str(selected["wake_mode"])),
        target_liveness=str(selected["liveness"]),
        wake_route="direct",
        private_route_qualification=qualification,
    )


def report_wake_job(
    conn: Any,
    *,
    relay_id: str,
    attempt_id: str,
    lease_id: str,
    result_code: str,
    adapter_revision: str | None,
    evidence: Mapping[str, Any] | None,
    now: datetime | str,
) -> dict[str, Any]:
    if result_code not in WAKE_REPORT_CODES:
        raise SessionRelayError("result_invalid", "unknown wake relay result code")
    p = marker(conn)
    row = conn.execute(
        "SELECT lease_id,completed_at,result_code,evidence,message_id,"
        "target_session_id FROM session_message_attempts "
        f"WHERE attempt_id={p} AND attempt_kind IN ('wake_relay','wake_broker')",
        (attempt_id,),
    ).fetchone()
    if row is None:
        raise SessionRelayError("attempt_missing", "wake attempt does not exist")
    if str(row[0] or "") != lease_id:
        raise SessionRelayError("lease_mismatch", "wake attempt lease does not match")
    if row[1] is not None:
        return absorb_completed_wake_report(
            conn, attempt_id, row, result_code, evidence, now
        )
    reported = str(row[2] or "")
    if reported == result_code and result_code in WAKE_DELIVERY_UNVERIFIED_RESULTS:
        return {"attempt_id": attempt_id, "result_code": result_code}
    if reported not in WAKE_DELIVERY_UNVERIFIED_RESULTS:
        try:
            require_job_lease(
                conn, relay_id=relay_id, job_kind="wake", job_id=attempt_id, now=now
            )
        except SessionRelayError:
            settled_row = conn.execute(
                f"SELECT completed_at,result_code FROM session_message_attempts "
                f"WHERE attempt_id={p}",
                (attempt_id,),
            ).fetchone()
            if (
                settled_row
                and settled_row[0]
                and str(settled_row[1] or "") == result_code
            ):
                return {"attempt_id": attempt_id, "result_code": result_code}
            raise
    completed_at = None if result_code in WAKE_DELIVERY_UNVERIFIED_RESULTS else now
    settled = conn.execute(
        "UPDATE session_message_attempts SET completed_at="
        + p
        + ",result_code="
        + p
        + f",adapter_revision=COALESCE(NULLIF({p},''),adapter_revision,"
        + "'session-relay-report-v1')"
        + ",evidence="
        + p
        + f" WHERE attempt_id={p} AND completed_at IS NULL",
        (
            instant_parameter(
                conn, None if completed_at is None else parse_instant(completed_at)
            ),
            result_code,
            str(adapter_revision or "").strip()[:128] or None,
            merge_redacted_evidence(row[3], evidence),
            attempt_id,
        ),
    )
    if settled.rowcount != 1:
        stored = conn.execute(
            f"SELECT result_code FROM session_message_attempts WHERE attempt_id={p}",
            (attempt_id,),
        ).fetchone()
        if str((stored or [""])[0] or "") not in ("", result_code):
            raise SessionRelayError(
                "report_conflict", "wake attempt was already reported"
            )
        return {"attempt_id": attempt_id, "result_code": result_code}
    if result_code in WAKE_DEFERRED_RESULTS:
        restore_deferred_wake_budget(
            conn,
            message_id=str(row[4] or ""),
            session_id=str(row[5] or ""),
            now=now,
            running_native_pid=(evidence or {}).get("running_native_pid"),
        )
    record_settled_wake_exit(conn, str(row[5] or ""), result_code, evidence, now)
    conn.commit()
    return {"attempt_id": attempt_id, "result_code": result_code}


def report_launch_job(
    conn: Any,
    *,
    relay_id: str,
    launch_id: str,
    lease_id: str,
    result_code: str,
    native_session_id: str | None,
    adapter_revision: str | None,
    evidence: Mapping[str, Any] | None,
    now: datetime | str,
) -> dict[str, Any]:
    if result_code == LAUNCH_PROGRESS_CODE:
        return report_launch_progress(
            conn,
            relay_id=relay_id,
            launch_id=launch_id,
            lease_id=lease_id,
            adapter_revision=adapter_revision,
            evidence=evidence,
            now=now,
        )
    if result_code not in LAUNCH_REPORT_CODES:
        raise SessionRelayError("result_invalid", "unknown launch relay result code")
    p = marker(conn)
    prior = conn.execute(
        "SELECT completed_at,result_code,native_session_id,batch_id "
        "FROM session_launch_attempts "
        f"WHERE launch_id={p} AND lease_id={p} AND relay_id={p}",
        (launch_id, lease_id, relay_id),
    ).fetchone()
    if prior is None:
        raise SessionRelayError(
            "attempt_missing", "this relay holds no such launch attempt lease"
        )
    if prior[0] is not None:
        prior_code = str(prior[1] or "")
        same_result = prior_code == result_code and str(prior[2] or "") == str(
            native_session_id or ""
        )
        if prior_code == "relay_lease_expired":
            return report_launch_progress(
                conn,
                relay_id=relay_id,
                launch_id=launch_id,
                lease_id=lease_id,
                adapter_revision=adapter_revision,
                evidence=evidence,
                now=now,
            )
        if not same_result:
            raise SessionRelayError(
                "report_conflict", "launch attempt was already reported"
            )
        launch = conn.execute(
            f"SELECT state,result_code FROM session_launches WHERE launch_id={p}",
            (launch_id,),
        ).fetchone()
        clear_relay_batch_when_drained(
            conn,
            relay_id=relay_id,
            batch_id=str(prior[3] or ""),
        )
        conn.commit()
        return {
            "launch_id": launch_id,
            "state": str(launch[0]),
            "result_code": str(launch[1] or ""),
        }
    from yoke_core.domain.session_launch_native_progress import native_attempt_pending
    from yoke_core.domain.session_launch_store import get_launch

    if not native_attempt_pending(conn, get_launch(conn, launch_id), now=now):
        require_job_lease(
            conn, relay_id=relay_id, job_kind="launch", job_id=launch_id, now=now
        )
    from yoke_core.domain.session_launch_execution import report_launch_attempt

    launch = report_launch_attempt(
        conn,
        launch_id=launch_id,
        lease_id=lease_id,
        result_code=result_code,
        native_session_id=native_session_id,
        adapter_revision=adapter_revision,
        evidence=redacted_evidence_document(evidence),
        now=now,
    )
    clear_relay_batch_when_drained(
        conn,
        relay_id=relay_id,
        batch_id=str(prior[3] or ""),
    )
    conn.commit()
    return {
        "launch_id": launch.launch_id,
        "state": launch.state,
        "result_code": launch.result_code,
    }


__all__ = [
    "LAUNCH_PROGRESS_CODE",
    "LAUNCH_REPORT_CODES",
    "claim_wake_job",
    "report_launch_job",
    "report_launch_progress",
    "report_wake_job",
]
