"""Hand an item's queued review notices to whoever holds it now.

A notice goes to the session holding the item's work claim through the
ordinary notice path (:func:`~yoke_core.domain.merge_queue_landing_notice.push_notice`):
a launched worker hears it through the existing wake, a session a person
opened reads it on its next prompt. Yoke starts no worker for a review
notice. With nobody holding the item the notice stays queued on it and the
next claimant receives it when it claims the item.

A notice is settled only once its recipient actually received it. One sent
to a holder that ended before reading it is sent again to the next holder,
under a key naming that holder, so each session hears it at most once.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping

from yoke_core.domain import db_backend
from yoke_core.domain.item_json_sections import read_json_section, upsert_json_section
from yoke_core.domain.merge_queue_landing_notice import (
    HOLDER,
    push_notice,
    resolve_lane_recipient,
)
from yoke_core.domain.review_watch import (
    REVIEW_WATCH_ORDERING,
    REVIEW_WATCH_SECTION,
    lock_item,
)


def _p(conn: Any) -> str:
    return "%s" if db_backend.connection_is_postgres(conn) else "?"


def _project_id(conn: Any, item_id: int) -> int | None:
    row = conn.execute(
        f"SELECT project_id FROM items WHERE id={_p(conn)}", (int(item_id),)
    ).fetchone()
    return int(row[0]) if row is not None and row[0] is not None else None


def waiting_notices(conn: Any, item_id: int) -> list[dict[str, Any]]:
    """The item's review notices no holder has received yet."""
    state = read_json_section(conn, item_id=int(item_id), section=REVIEW_WATCH_SECTION)
    return [
        dict(notice) for notice in (state or {}).get("notices") or ()
        if isinstance(notice, Mapping) and not notice.get("delivered")
    ]


def deliver_review_notices(conn: Any, item_id: int, *, now: datetime) -> dict[str, int]:
    """Send every undelivered notice to the item's holder; the caller commits.

    Answers how many reached the holder (``delivered``), were accepted but
    not yet read (``queued``), and wait on the item for a holder
    (``waiting``).
    """
    counts = {"delivered": 0, "queued": 0, "waiting": 0}
    project_id = _project_id(conn, item_id)
    if project_id is None:
        return counts
    lock_item(conn, item_id)
    state = read_json_section(conn, item_id=int(item_id), section=REVIEW_WATCH_SECTION)
    notices = [dict(n) for n in (state or {}).get("notices") or () if isinstance(n, Mapping)]
    pending = [notice for notice in notices if not notice.get("delivered")]
    if not pending:
        return counts
    session_id, _actor, route = resolve_lane_recipient(
        conn, item_id=int(item_id), project_id=project_id
    )
    if route != HOLDER:
        counts["waiting"] = len(pending)
        return counts
    for notice in pending:
        text = str(notice.get("text") or "")
        result = push_notice(
            conn,
            item_id=int(item_id),
            project_id=project_id,
            body_for_route=lambda _route, text=text: text,
            idempotency_key=f"review-notice:{item_id}:{notice.get('key')}:{session_id}",
            now=now,
            owner_session_id=session_id,
        )
        notice["session_id"] = session_id
        notice["delivered"] = result == "delivered"
        counts["delivered" if notice["delivered"] else "queued"] += 1
    upsert_json_section(
        conn,
        item_id=int(item_id),
        section=REVIEW_WATCH_SECTION,
        payload={**(state or {}), "notices": notices},
        ordering=REVIEW_WATCH_ORDERING,
    )
    return counts


__all__ = ["deliver_review_notices", "waiting_notices"]
