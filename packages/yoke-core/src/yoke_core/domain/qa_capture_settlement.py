"""Settle captured QA runs that a terminal plan execution would freeze."""

from __future__ import annotations

import json
from typing import Any, Mapping
from datetime import datetime

from yoke_contracts.timestamps import parse_instant, utc_now
from yoke_core.domain.db_helpers import instant_parameter
from yoke_core.domain.qa_constants import case_outcome_for_verdict
from yoke_core.domain.qa_plan_execution_store import marker, result_rows
from yoke_core.domain.qa_run_verdict_record import (
    QaRunWrite,
    insert_qa_run,
    update_qa_run,
)
from yoke_core.domain.schema_common import _table_exists


CAPTURE_RUNNERS = ("browser_substrate", "host_control", "agent_mission")
INFLIGHT_CASE_FAILURE_VERDICT = "error"
UNREVIEWED_CAPTURE_VERDICT = "error"
UNREVIEWED_CAPTURE_REASON = (
    "execution ended without a review verdict; capture settled by execution termination"
)


def stamp_reviewed_capture(
    conn: Any,
    case: Mapping[str, Any],
    *,
    verdict: str,
    rationale: str,
    created_at: datetime | str,
) -> QaRunWrite:
    """Judge the actual capture while retaining its start and proof payload.

    The review audit associates this judgment with the capture; no second
    execution is created. Exact replay is a no-op; conflicting final judgments
    refuse rather than silently leaving a different verdict in place.
    """
    from yoke_core.domain.qa_requirement_scope import lock_requirement_scope

    lock_requirement_scope(conn, int(case["requirement_id"]))
    p = marker(conn)
    capture = conn.execute(
        f"SELECT qa_requirement_id,verdict,verdict_reason FROM qa_runs WHERE id={p}",
        (int(case["capture_run_id"]),),
    ).fetchone()
    if capture is None or int(capture[0]) != int(case["requirement_id"]):
        raise ValueError(
            "qa_review_capture_mismatch: capture does not belong to the reviewed "
            "requirement; rebuild the review bundle from the actual execution"
        )
    if capture[1] is not None:
        if capture[1] != verdict or str(capture[2] or "") != rationale:
            raise ValueError(
                "qa_review_capture_conflict: the named capture already has a final judgment"
            )
        return QaRunWrite(int(case["capture_run_id"]))
    return update_qa_run(
        conn,
        int(case["capture_run_id"]),
        {"verdict": verdict, "verdict_reason": rationale},
        unjudged_only=True,
        default_completed_at=created_at,
    )


def settle_unreviewed_execution_captures(
    conn: Any,
    execution: Mapping[str, Any],
) -> None:
    """Settle unusable captures; completed captures retain typed review authority."""
    if not _table_exists(conn, "qa_runs"):
        return
    from yoke_core.domain.qa_plan_review import _execution_capture_run_id
    from yoke_core.domain.db_helpers import query_one
    import json

    bundle = query_one(
        conn,
        "SELECT bundle_json FROM qa_plan_review_bundles WHERE execution_id=%s",
        (str(execution["id"]),),
    )
    reviewable = (
        {
            int(case["capture_run_id"])
            for case in json.loads(bundle["bundle_json"])["cases"]
        }
        if bundle
        else set()
    )

    cases = {
        int(case["requirement_id"]): case
        for case in execution.get("roster") or []
        if case.get("requirement_id") is not None
        and case.get("runner_id") in CAPTURE_RUNNERS
    }
    # A judged result needs no cleanup; a result without a capture binding
    # gives no authority to choose another attempt for the requirement.
    captures = [
        (int(row["requirement_id"]), _execution_capture_run_id(case, row["result"]))
        for row in result_rows(conn, str(execution["id"]))
        if (case := cases.get(int(row["requirement_id"]))) is not None
        and row["result"].get("verdict") is None
        and (
            row["result"].get("qa_run_id") is not None
            or row["result"].get("run_id") is not None
        )
    ]
    if not captures:
        return
    placeholder = marker(conn)
    runners = ", ".join(placeholder for _ in CAPTURE_RUNNERS)
    bindings = " OR ".join(
        f"(qa_requirement_id={placeholder} AND id={placeholder})" for _ in captures
    )
    # A case blocked before it started judged nothing, so it keeps no verdict.
    unjudged = conn.execute(
        f"SELECT id, verdict_reason FROM qa_runs WHERE ({bindings}) "
        f"AND performed_by IN ({runners}) AND verdict IS NULL "
        "AND COALESCE(case_outcome,'')<>'blocked_on_precondition' ORDER BY id",
        (*(value for binding in captures for value in binding), *CAPTURE_RUNNERS),
    ).fetchall()
    now = utc_now()
    for row in unjudged:
        if int(row["id"] if hasattr(row, "keys") else row[0]) in reviewable:
            continue
        update_qa_run(
            conn,
            int(row["id"] if hasattr(row, "keys") else row[0]),
            {
                "verdict": UNREVIEWED_CAPTURE_VERDICT,
                # A reason recorded with the capture, such as a rejected
                # probe reply, stays beside why the capture was settled.
                "verdict_reason": "; ".join(
                    filter(
                        None,
                        (
                            UNREVIEWED_CAPTURE_REASON,
                            row["verdict_reason"] if hasattr(row, "keys") else row[1],
                        ),
                    )
                ),
            },
            unjudged_only=True,
            default_completed_at=now,
        )


def record_inflight_case_failure(
    conn: Any,
    execution: Mapping[str, Any],
    *,
    reason: str,
) -> None:
    """Record the failed run for the case a terminal execution left in flight.

    A case whose runner raised before recording anything leaves its
    requirement with no run of its own, and every latest-run projection
    reads that absence as "queued" — indistinguishable from a case nobody
    ever tried. The reasons below are the ones a client writes after its
    own case execution raised, so they are the evidence that this case WAS
    tried, and the plan reads failed instead of pending forever. A case that
    failed before any host contact judged nothing: it records the unstarted
    ``blocked_on_precondition`` outcome with no verdict, as a failed mission
    preparation does, so its setup blocker never reads as a product result.
    An execution the stale sweep settled is deliberately excluded: nobody was
    driving it, so whether its first case had begun is unknown.
    """
    from yoke_core.domain.qa_plan_execution_abort_reason import (
        CASE_EXECUTION_ERROR_REASON,
        PRE_HOST_ERROR_REASON,
        abort_reason_code,
        abort_reason_error_code,
    )

    if abort_reason_code(reason) not in {
        CASE_EXECUTION_ERROR_REASON,
        PRE_HOST_ERROR_REASON,
    }:
        return
    if not _table_exists(conn, "qa_runs"):
        return
    roster = execution.get("roster") or []
    ordinal = int(execution["cursor_ordinal"])
    if ordinal >= len(roster):
        return
    case = roster[ordinal]
    requirement_id = case.get("requirement_id")
    if requirement_id is None:
        return
    placeholder = marker(conn)
    started_at = parse_instant(execution.get("created_at"))
    existing = conn.execute(
        f"SELECT id FROM qa_runs WHERE qa_requirement_id={placeholder} "
        f"AND created_at >= {placeholder} LIMIT 1",
        (int(requirement_id), instant_parameter(conn, started_at)),
    ).fetchone()
    if existing is not None:
        return
    now = utc_now()
    error_code = abort_reason_error_code(reason)
    pre_host = abort_reason_code(reason) == PRE_HOST_ERROR_REASON
    verdict = None if pre_host else INFLIGHT_CASE_FAILURE_VERDICT
    insert_qa_run(
        conn,
        qa_requirement_id=int(requirement_id),
        performed_by=str(case.get("runner_id") or ""),
        qa_kind=str(case.get("qa_kind") or ""),
        verdict=verdict,
        verdict_reason=f"case execution ended before it recorded a run: {reason}",
        # Evidence binding keeps these fields and adds the execution's own.
        raw_result=json.dumps(
            {"error_code": error_code, **({"case_started": False} if pre_host else {})}
        ),
        # A pre-host failure is a failed capture; otherwise no capture stage
        # was reached, so the row carries a verdict and no execution_status.
        execution_status="capture_failed" if pre_host else None,
        case_outcome=(
            "blocked_on_precondition"
            if pre_host
            else case_outcome_for_verdict(INFLIGHT_CASE_FAILURE_VERDICT)
        ),
        capture_degraded_reason=error_code if pre_host else None,
        started_at=started_at,
        completed_at=now,
        created_at=now,
    )


__all__ = [
    "CAPTURE_RUNNERS",
    "INFLIGHT_CASE_FAILURE_VERDICT",
    "UNREVIEWED_CAPTURE_REASON",
    "UNREVIEWED_CAPTURE_VERDICT",
    "record_inflight_case_failure",
    "settle_unreviewed_execution_captures",
    "stamp_reviewed_capture",
]
