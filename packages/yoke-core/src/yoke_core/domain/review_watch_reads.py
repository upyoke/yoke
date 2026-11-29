"""Lease, record and queue the reads of a watched review request.

:mod:`yoke_core.domain.review_watch` finds what is watched and owns its
stored state; this is how a read changes it. A relay's read is leased first
and counts only under that lease. Every read is compared with the last one
and what changed is queued once, by its key, for
:mod:`yoke_core.domain.review_watch_delivery` to hand to the holder.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Optional
from uuid import uuid4

from yoke_contracts.review_request import (
    PROVIDER_APP,
    ReviewRequest,
    request_from_snapshot,
    request_snapshot,
)
from yoke_contracts.session_control.review_watch import (
    REVIEW_CHECK_BATCH_LIMIT,
    REVIEW_CHECK_LEASE_SECONDS,
)
from yoke_contracts.timestamps import format_instant

from yoke_core.domain.review_watch import (
    Watched,
    is_due,
    lease_live,
    reload,
    save,
    watched_requests,
)
from yoke_core.domain.review_watch_events import (
    ReviewEvent,
    read_failing_event,
    review_events,
)

#: Notices kept on the item, delivered or not; the oldest delivered go first.
NOTICE_LIMIT = 20
#: Consecutive failed reads before the holder is told the watch is failing.
FAILING_READS = 3


def relay_reads_reviews(conn: Any, *, actor_id: int, project_ids: Iterable[int]) -> bool:
    """Whether this person's relay has a ``gh``/``glab`` request to keep reading.

    While it does, the relay keeps its ordinary once-a-minute poll instead of
    backing off as an idle machine with nothing to launch.
    """
    return any(
        watch.provider != PROVIDER_APP
        and str(watch.request.get("watcher_actor_id") or "") == str(actor_id)
        for watch in watched_requests(conn, project_ids)
    )


def lease_relay_checks(
    conn: Any,
    *,
    actor_id: int,
    machine_id: str,
    project_ids: Iterable[int],
    now: datetime,
) -> list[dict[str, Any]]:
    """Lease the due ``gh``/``glab`` reads this relay's person opened.

    Only the developer whose sign-in opened a request can read it, so only a
    relay of that person, serving the item's project, is handed it. A lease
    keeps two of their machines from reading the same request at once.
    """
    checks: list[dict[str, Any]] = []
    for watch in watched_requests(conn, project_ids):
        if len(checks) >= REVIEW_CHECK_BATCH_LIMIT:
            break
        if watch.provider == PROVIDER_APP:
            continue
        if str(watch.request.get("watcher_actor_id") or "") != str(actor_id):
            continue
        if not is_due(watch, now) or lease_live(watch, now):
            continue
        fresh = reload(conn, watch)
        if fresh is None or not is_due(fresh, now) or lease_live(fresh, now):
            conn.rollback()
            continue
        lease_id = str(uuid4())
        fresh.state["lease"] = {
            "lease_id": lease_id,
            "machine_id": machine_id,
            "expires_at": format_instant(now + timedelta(seconds=REVIEW_CHECK_LEASE_SECONDS)),
        }
        save(conn, fresh)
        conn.commit()
        checks.append({
            "item_id": fresh.item_id,
            "project_id": fresh.project_id,
            "public_ref": fresh.public_ref,
            "lease_id": lease_id,
            "provider": fresh.provider,
            "number": fresh.number,
            "source": str(fresh.request.get("source") or ""),
            "target": str(fresh.request.get("target") or ""),
        })
    return checks


def _queue(watch: Watched, events: Iterable[ReviewEvent], now: datetime) -> int:
    notices = [dict(n) for n in watch.state.get("notices") or () if isinstance(n, Mapping)]
    keys = {str(notice.get("key") or "") for notice in notices}
    added = 0
    for event in events:
        if event.key in keys:
            continue
        keys.add(event.key)
        notices.append({
            "key": event.key,
            "kind": event.kind,
            "text": event.text,
            "observed_at": format_instant(now),
            "delivered": False,
        })
        added += 1
    while len(notices) > NOTICE_LIMIT:
        drop = next((i for i, n in enumerate(notices) if n.get("delivered")), 0)
        notices.pop(drop)
    watch.state["notices"] = notices
    return added


def record_read(
    conn: Any,
    watch: Watched,
    *,
    now: datetime,
    request: Optional[ReviewRequest] = None,
    error_code: str = "",
    error: str = "",
    lease_id: str | None = None,
) -> Optional[int]:
    """Store one read of ``watch`` and queue what changed; ``None`` if refused.

    A relay's read counts only under the lease it was handed, so a late
    answer from a machine whose lease lapsed cannot overwrite a newer read.
    The caller commits and then delivers.
    """
    fresh = reload(conn, watch)
    if fresh is None:
        return 0
    if lease_id is not None:
        if str((fresh.state.get("lease") or {}).get("lease_id") or "") != lease_id:
            return None
    fresh.state.pop("lease", None)
    events: list[ReviewEvent] = []
    if request is not None:
        previous = request_from_snapshot(fresh.state.get("seen"))
        events = review_events(
            previous, request, public_ref=fresh.public_ref, command=fresh.command
        )
        fresh.state["seen"] = request_snapshot(request)
        fresh.state["read_at"] = format_instant(now)
        fresh.state.pop("read_error", None)
    else:
        failure = dict(fresh.state.get("read_error") or {})
        if failure.get("code") != error_code:
            failure = {"code": error_code, "since": format_instant(now), "count": 0}
        failure["count"] = int(failure.get("count") or 0) + 1
        failure["message"] = error[:500]
        failure["at"] = format_instant(now)
        fresh.state["read_error"] = failure
        if failure["count"] == FAILING_READS:
            events.append(read_failing_event(
                public_ref=fresh.public_ref, where=fresh.where, code=error_code,
                message=failure["message"], since=failure["since"],
            ))
    added = _queue(fresh, events, now)
    save(conn, fresh)
    watch.state = fresh.state
    return added


def queue_events(conn: Any, watch: Watched, events: Iterable[ReviewEvent], *, now: datetime) -> int:
    """Queue notices that come from no read (a stalled watch); caller commits."""
    fresh = reload(conn, watch)
    if fresh is None:
        return 0
    added = _queue(fresh, events, now)
    if added:
        save(conn, fresh)
    watch.state = fresh.state
    return added


__all__ = [
    "FAILING_READS",
    "NOTICE_LIMIT",
    "lease_relay_checks",
    "relay_reads_reviews",
    "queue_events",
    "record_read",
]
