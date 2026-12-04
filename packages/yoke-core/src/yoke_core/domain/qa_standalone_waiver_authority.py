"""Who may write against a standalone plan run's case.

A live run's cases belong to the session walking them. Once the run has
ended nobody walks them any more, so a live project steering seat may record
the operator's waiver on a case it left open. Every other write stays with
the run's own session.
"""

from __future__ import annotations

from typing import Any, Optional

from yoke_core.domain.db_helpers import query_one
from yoke_core.domain.qa_plan_execution_schema import TERMINAL_PLAN_EXECUTION_STATES
from yoke_core.domain.schema_common import _column_exists

OWNED_CODE = "standalone_execution_owned"


def _execution(conn: Any, requirement_id: int) -> Optional[dict[str, Any]]:
    from yoke_core.domain.qa_plan_execution_store import marker

    row = query_one(
        conn,
        "SELECT e.id, e.session_id, e.state, e.standalone_plan_id, e.item_id, "
        "e.deployment_run_id FROM qa_requirements q "
        "JOIN qa_plan_executions e ON e.id=q.standalone_execution_id "
        f"WHERE q.id={marker(conn)}",
        (int(requirement_id),),
    )
    return dict(row) if row is not None else None


def _operator_waiver(request: Any) -> bool:
    return (
        request.function == "qa.requirement.waive"
        and request.payload.get("source") == "operator"
    )


def standalone_case_verdict(
    conn: Any, request: Any, requirement_id: int
) -> Optional[tuple[bool, Optional[str], Optional[str]]]:
    """The verdict for a standalone case, or None when the row is not one."""
    if not _column_exists(conn, "qa_requirements", "standalone_execution_id"):
        return None
    execution = _execution(conn, requirement_id)
    if execution is None:
        return None
    session_id = str(request.actor.session_id or "")
    if str(execution["session_id"]) == session_id:
        return True, None, None
    ended = execution["state"] in TERMINAL_PLAN_EXECUTION_STATES
    if ended and _operator_waiver(request):
        from yoke_core.domain.qa_plan_execution_stop import steering_seat_covers

        if steering_seat_covers(conn, execution, session_id=session_id):
            return True, None, None
        return (
            False,
            OWNED_CODE,
            f"Standalone run {execution['id']} has ended; only a live steering "
            "seat over its project may record the operator's waiver. Ask "
            "steering to run yoke qa requirement waive --requirement-id "
            f"{requirement_id} --source operator --force --rationale R",
        )
    if ended:
        return (
            False,
            OWNED_CODE,
            f"Standalone run {execution['id']} has ended; its open case settles "
            "when the plan runs again, or steering records the operator's "
            "waiver with yoke qa requirement waive --source operator --force",
        )
    return (
        False,
        OWNED_CODE,
        f"This standalone case belongs to live run {execution['id']} of "
        "another session; have its owner record the evidence",
    )


__all__ = ["OWNED_CODE", "standalone_case_verdict"]
