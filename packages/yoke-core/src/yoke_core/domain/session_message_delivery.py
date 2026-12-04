"""Durable hook leases, receipt expiry, and wake eligibility."""

from __future__ import annotations

from yoke_contracts.timestamps import parse_instant

from yoke_core.domain.db_helpers import instant_parameter

import json
import uuid
from datetime import datetime, timedelta
from typing import Any

from yoke_contracts.session_control.capabilities import capability_for_surface
from yoke_core.domain import db_backend
from yoke_core.domain.actor_message_recipients import expire_due_actor_recipients
from yoke_core.domain.session_message_delivery_projection import (
    delivery_message_projection,
)
from yoke_core.domain.session_message_launch_queue import bind_item_launch_mail
from yoke_core.domain.session_message_lease_complete import complete_hook_lease
from yoke_core.domain.session_message_reminders import due_reminder_rows
from yoke_core.domain.session_message_types import (
    row_dict,
    utc_now,
)


HOOK_LEASE_SECONDS = 30


def _p(conn: Any) -> str:
    return "%s" if db_backend.connection_is_postgres(conn) else "?"


def _begin_mutation(conn: Any) -> None:
    if not db_backend.connection_is_postgres(conn) and not bool(
        getattr(conn, "in_transaction", False)
    ):
        conn.execute("BEGIN IMMEDIATE")


def _session_capability(conn: Any, session_id: str):
    """The live session's surface facts, or None when it cannot be reached."""
    row = conn.execute(
        f"SELECT executor_surface,terminated_at FROM harness_sessions WHERE session_id={_p(conn)}",
        (session_id,),
    ).fetchone()
    if row is None or row[1] is not None:
        return None
    return capability_for_surface(str(row[0] or ""))


def _eligible_hook_event(conn: Any, session_id: str, hook_event: str) -> bool:
    capability = _session_capability(conn, session_id)
    return capability is not None and hook_event in capability.inject_events


def _expire_rows(conn: Any, *, now: datetime) -> int:
    marker = _p(conn)
    stamp = instant_parameter(conn, now)
    lock = " FOR UPDATE OF r" if db_backend.connection_is_postgres(conn) else ""
    leases = conn.execute(
        "SELECT r.injection_lease_id FROM session_message_recipients r "
        "JOIN session_messages m ON m.message_id=r.message_id "
        "WHERE r.state IN ('pending','injected') "
        f"AND m.expires_at<={marker}" + lock,
        (stamp,),
    ).fetchall()
    conn.execute(
        "UPDATE session_message_recipients SET state='expired', expired_at="
        + marker
        + ", injection_lease_id=NULL, injection_leased_at=NULL, "
        "injection_lease_expires_at=NULL WHERE state IN ('pending','injected') "
        "AND EXISTS (SELECT 1 FROM session_messages m "
        "WHERE m.message_id=session_message_recipients.message_id "
        f"AND m.expires_at<={marker})",
        (stamp, stamp),
    )
    for row in leases:
        if row[0]:
            conn.execute(
                "UPDATE session_message_attempts SET completed_at="
                + marker
                + ", result_code='recipient_expired' WHERE lease_id="
                + marker
                + " AND completed_at IS NULL",
                (stamp, str(row[0])),
            )
    return len(leases)


def expire_due_recipients(conn: Any, *, now: datetime | None = None) -> int:
    """Converge every due, unacknowledged receipt through one mutation.

    Session and person receipts both persist here, set-based. The relay
    claim cycle runs it on the server's cadence; reads never do, because
    they already show a due receipt as expired
    (:mod:`yoke_core.domain.session_message_receipt_expiry`). Returns the
    number of session receipts expired.

    The work is bounded by the due receipts alone. Settled QA wait and
    review wakes are withdrawn by the event that settles them, never here:
    acknowledge and relay claim call this inside their own request.
    """
    now = parse_instant(utc_now() if now is None else now)
    _begin_mutation(conn)
    try:
        count = _expire_rows(conn, now=now)
        expire_due_actor_recipients(conn, now=now)
        conn.commit()
        return count
    except Exception:
        conn.rollback()
        raise


def _leasable_receipt(marker: str) -> str:
    """The receipts a hook may lease at one instant, bound as three parameters.

    In order they are the session, then the instant twice: once for message
    expiry and once for an abandoned lease.
    """
    return (
        f"r.session_id={marker} AND r.state='pending' "
        f"AND m.cancelled_at IS NULL AND m.expires_at>{marker} "
        "AND (r.injection_lease_id IS NULL "
        f"OR r.injection_lease_expires_at<={marker})"
    )


def _lease_candidates(
    conn: Any,
    *,
    session_id: str,
    now: datetime,
    limit: int,
) -> list[dict[str, Any]]:
    marker = _p(conn)
    stamp = instant_parameter(conn, now)
    lock = (
        " FOR UPDATE OF r SKIP LOCKED"
        if db_backend.connection_is_postgres(conn)
        else ""
    )
    rows = conn.execute(
        "SELECT r.message_id,r.session_id,r.project_id,r.state,"
        "r.injection_lease_id,m.body,"
        "m.sender_actor_id,m.sender_session_id,m.sender_surface,m.created_at "
        "FROM session_message_recipients r "
        "JOIN session_messages m ON m.message_id=r.message_id "
        f"WHERE {_leasable_receipt(marker)} "
        "ORDER BY m.created_at,r.message_id LIMIT " + marker + lock,
        (
            session_id,
            stamp,
            stamp,
            max(1, min(int(limit), 50)),
        ),
    ).fetchall()
    return [row_dict(row) for row in rows]


def _pending_receipt_count(conn: Any, *, session_id: str, now: datetime) -> int:
    marker = _p(conn)
    row = conn.execute(
        "SELECT COUNT(*) FROM session_message_recipients r "
        "JOIN session_messages m ON m.message_id=r.message_id "
        f"WHERE r.session_id={marker} AND r.state='pending' "
        f"AND m.cancelled_at IS NULL AND m.expires_at>{marker}",
        (session_id, instant_parameter(conn, now)),
    ).fetchone()
    return int(row[0])


def deliverable_message_count(
    conn: Any, *, session_id: str, created_after: datetime
) -> int:
    """Count the new messages this session's next tool hook would deliver.

    A watch that holds the turn open asks this to decide whether ending the
    call would deliver anything. Only messages created after *created_after*
    count, so one a hook cannot deliver never ends a second watch. Reminders
    do not count.
    """
    capability = _session_capability(conn, session_id)
    # The yield ends the watch's call non-zero: count only where that call's
    # own hook can inject what was counted.
    if capability is None or capability.failed_tool_event not in capability.inject_events:
        return 0
    marker = _p(conn)
    now = instant_parameter(conn, utc_now())
    row = conn.execute(
        "SELECT COUNT(*) FROM session_message_recipients r "
        "JOIN session_messages m ON m.message_id=r.message_id "
        f"WHERE {_leasable_receipt(marker)} AND m.created_at>{marker}",
        (session_id, now, now, instant_parameter(conn, created_after)),
    ).fetchone()
    return int(row[0])


def lease_for_hook(
    conn: Any,
    *,
    session_id: str,
    hook_event: str,
    limit: int,
) -> dict[str, Any] | None:
    """Atomically lease pending receipts, then due reminders, for one delivery.

    A reminder is an injected receipt still unacknowledged past its backoff
    (:mod:`yoke_core.domain.session_message_reminders`); it leases and
    settles exactly like a first delivery and carries ``shown_count``.
    """
    if not _eligible_hook_event(conn, session_id, hook_event):
        return None
    current = utc_now()
    marker = _p(conn)
    lease_id = str(uuid.uuid4())
    leased: list[dict[str, Any]] = []
    _begin_mutation(conn)
    try:
        bind_item_launch_mail(conn, session_id=session_id, now=current)
        _expire_rows(conn, now=current)
        pending_count = _pending_receipt_count(conn, session_id=session_id, now=current)
        rows = _lease_candidates(
            conn,
            session_id=session_id,
            now=current,
            limit=limit,
        )
        rows += due_reminder_rows(
            conn,
            session_id=session_id,
            now=parse_instant(current),
            limit=max(1, min(int(limit), 50)) - len(rows),
        )
        leased_at = instant_parameter(conn, current)
        lease_expires = instant_parameter(
            conn, current + timedelta(seconds=HOOK_LEASE_SECONDS)
        )
        for row in rows:
            old_lease = str(row.get("injection_lease_id") or "")
            if old_lease:
                conn.execute(
                    "UPDATE session_message_attempts SET completed_at="
                    + marker
                    + ",result_code='hook_lease_expired' WHERE lease_id="
                    + marker
                    + " AND completed_at IS NULL",
                    (leased_at, old_lease),
                )
            cursor = conn.execute(
                "UPDATE session_message_recipients SET injection_lease_id="
                + marker
                + ", injection_leased_at="
                + marker
                + ", injection_lease_expires_at="
                + marker
                + " WHERE message_id="
                + marker
                + " AND session_id="
                + marker
                + " AND state="
                + marker
                + " AND (injection_lease_id IS NULL "
                "OR injection_lease_expires_at<=" + marker + ")",
                (
                    lease_id,
                    leased_at,
                    lease_expires,
                    row["message_id"],
                    session_id,
                    row["state"],
                    leased_at,
                ),
            )
            if cursor.rowcount != 1:
                continue
            attempt_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO session_message_attempts "
                "(attempt_id,message_id,target_session_id,attempt_kind,"
                "adapter_revision,lease_id,started_at,evidence) VALUES ("
                + ",".join(marker for _ in range(8))
                + ")",
                (
                    attempt_id,
                    row["message_id"],
                    session_id,
                    "hook",
                    "session-message-hook-v1",
                    lease_id,
                    leased_at,
                    json.dumps({"hook_event": hook_event}, sort_keys=True),
                ),
            )
            message = delivery_message_projection(conn, row)
            if row["state"] == "injected":
                message["shown_count"] = int(row["injection_count"] or 0)
            leased.append(message)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    if not leased:
        return None
    return {
        "lease_id": lease_id,
        "messages": leased,
        "remaining_count": max(
            0, pending_count - sum(1 for m in leased if "shown_count" not in m)
        ),
    }


__all__ = [
    "complete_hook_lease",
    "deliverable_message_count",
    "expire_due_recipients",
    "lease_for_hook",
]
