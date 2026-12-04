"""A standalone rerun takes over the open checks its ended runs left behind.

Every standalone run inserts a fresh copy of each case it walks. Without a
link, a copy from an ended run that never passed keeps counting as open, and
plan retirement lists it forever. The rerun's copy becomes its declared
replacement, so the old copy settles while its runs stay as history: a failed
attempt still reads as a fail. Rows of a live run, rows that already passed
or settled, and deployment or item copies are never touched.
"""

from __future__ import annotations

from typing import Any

from yoke_core.domain.db_helpers import query_rows
from yoke_core.domain.qa_latest_execution import latest_execution_id_sql
from yoke_core.domain.qa_obligation_settlement import settled_obligation_sql
from yoke_core.domain.qa_plan_execution_schema import TERMINAL_PLAN_EXECUTION_STATES
from yoke_core.domain.qa_requirement_replacement import point_at_replacement
from yoke_core.domain.qa_requirement_scope import lock_requirement_scope

_TERMINAL_SQL = ", ".join(map(repr, sorted(TERMINAL_PLAN_EXECUTION_STATES)))


def replace_ended_copies(conn: Any, requirement_id: int) -> list[int]:
    """Point each unsettled same-case copy of an ended run at the new row.

    Returns the replaced requirement ids. The caller commits with the run.
    The obligation-scope lock comes before any row lock, the order
    ``point_at_replacement`` and every other correction writer take them in.
    """
    lock_requirement_scope(conn, int(requirement_id))
    rows = query_rows(
        conn,
        "SELECT q.id FROM qa_requirements q "
        "JOIN qa_requirements n ON n.id=%s "
        "JOIN qa_plan_executions e ON e.id=q.standalone_execution_id "
        "WHERE q.standalone_execution_id IS NOT NULL "
        "AND q.standalone_execution_id<>n.standalone_execution_id "
        "AND q.plan_id=n.plan_id AND q.plan_case_key=n.plan_case_key "
        "AND q.host_baseline IS NOT DISTINCT FROM n.host_baseline "
        "AND q.execution_target_digest IS NOT DISTINCT FROM n.execution_target_digest "
        "AND q.target_env IS NOT DISTINCT FROM n.target_env "
        f"AND e.state IN ({_TERMINAL_SQL}) "
        f"AND NOT {settled_obligation_sql(conn, 'q')} "
        "AND NOT EXISTS (SELECT 1 FROM qa_runs r WHERE "
        f"r.id=({latest_execution_id_sql('q.id')}) AND r.verdict='pass') "
        "ORDER BY q.id FOR UPDATE OF q",
        (int(requirement_id),),
    )
    replaced = [int(row["id"]) for row in rows]
    for old_id in replaced:
        point_at_replacement(conn, old_id, int(requirement_id))
    return replaced


__all__ = ["replace_ended_copies"]
