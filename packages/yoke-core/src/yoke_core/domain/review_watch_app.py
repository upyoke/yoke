"""The control plane's share of the review watch, run by upkeep about once a minute.

Requests opened through the Yoke GitHub App are read here with the App, the
same way the landing observer reads merge-queue landings. Requests opened
with ``gh`` or ``glab`` are read by the developer's relay instead; here they
are only checked for silence: a watch no relay has read for
:data:`STALLED_SECONDS` tells the holder once that its notices are paused,
because a watch that stops silently would look exactly like a review where
nothing happened. A read a relay took and never answered says that relay is
running but failing, which the holder is told instead of to start it. Every
pass also retries delivery of queued notices, so a notice whose holder ended
before reading it reaches the next holder.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Iterable, Optional

from yoke_contracts.review_request import PROVIDER_APP, ReviewHostError, ReviewRequest
from yoke_contracts.session_control.review_watch import REVIEW_CHECK_LEASE_SECONDS
from yoke_contracts.timestamps import format_instant, parse_instant, utc_now

from yoke_core.domain.project_identity import render_item_ref
from yoke_core.domain.review_watch import (
    Watched,
    is_due,
    lock_item,
    save,
    watched_requests,
)
from yoke_core.domain.review_watch_delivery import deliver_review_notices
from yoke_core.domain.review_watch_events import (
    reads_unanswered_event,
    watch_stalled_event,
)
from yoke_core.domain.review_watch_reads import queue_events, record_read

#: Silence after which a ``gh``/``glab`` watch tells the holder it is paused.
STALLED_SECONDS = 600
#: How long a relay may hold a read before its silence counts as a failure;
#: longer than its wait for the network, shorter than the lease it renews.
UNANSWERED_SECONDS = 180


def read_with_app(watch: Watched) -> ReviewRequest:
    """Read ``watch``'s request through the project's Yoke GitHub App."""
    from yoke_core.domain.merge_context import MergeArgs, MergeContext
    from yoke_core.domain.review_landing_app_api import app_review_host

    ctx = MergeContext(
        args=MergeArgs(branch="", target=str(watch.request.get("target") or "")),
        repo_root="",
        project=watch.slug,
    )
    return app_review_host(ctx).read(watch.number)


def _last_heard(watch: Watched) -> Optional[datetime]:
    values = (
        watch.state.get("read_at"),
        (watch.state.get("read_error") or {}).get("at"),
        watch.state.get("watch_since"),
    )
    heard = [parse_instant(value) for value in values if value not in (None, "")]
    return max(heard, default=None)


def _lease_taken(watch: Watched) -> Optional[datetime]:
    """When a relay took the read nobody has answered yet, if one did."""
    expires = (watch.state.get("lease") or {}).get("expires_at")
    if expires in (None, ""):
        return None
    return parse_instant(expires) - timedelta(seconds=REVIEW_CHECK_LEASE_SECONDS)


def _check_silence(conn: Any, watch: Watched, now: datetime) -> int:
    last = _last_heard(watch)
    if last is None:
        lock_item(conn, watch.item_id)
        watch.state["watch_since"] = format_instant(now)
        save(conn, watch)
        return 0
    if now - last < timedelta(seconds=STALLED_SECONDS):
        return 0
    taken = _lease_taken(watch)
    if taken is not None and now - taken < timedelta(seconds=UNANSWERED_SECONDS):
        return 0  # a relay is reading it now
    if taken is not None and now - taken < timedelta(seconds=STALLED_SECONDS):
        return queue_events(conn, watch, [reads_unanswered_event(
            public_ref=watch.public_ref, where=watch.where,
            machine_id=str(watch.state["lease"].get("machine_id") or ""),
            taken=format_instant(taken), since=format_instant(last),
        )], now=now)
    return queue_events(conn, watch, [watch_stalled_event(
        public_ref=watch.public_ref, where=watch.where,
        provider=watch.provider, since=format_instant(last),
    )], now=now)


def observe_review_requests(
    conn: Any,
    project_ids: Iterable[int],
    *,
    now: datetime | None = None,
    read_app: Callable[[Watched], ReviewRequest] = read_with_app,
) -> dict[str, Any]:
    """Read due App requests, flag silent relay watches, deliver what is queued.

    One item's failure is recorded under ``errors`` and spares the rest.
    """
    current = utc_now() if now is None else parse_instant(now)
    result: dict[str, Any] = {"watched": 0, "read": 0, "notices": 0, "delivered": 0}
    try:
        watching = watched_requests(conn, project_ids)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    result["watched"] = len(watching)
    errors: list[str] = []
    for watch in watching:
        try:
            if watch.provider == PROVIDER_APP:
                if is_due(watch, current):
                    try:
                        request = read_app(watch)
                    except ReviewHostError as exc:
                        added = record_read(
                            conn, watch, now=current, error_code=exc.reason, error=str(exc)
                        )
                    else:
                        added = record_read(conn, watch, now=current, request=request)
                        result["read"] += 1
                    result["notices"] += added or 0
            else:
                result["notices"] += _check_silence(conn, watch, current)
            conn.commit()
            if any(not n.get("delivered") for n in watch.state.get("notices") or ()):
                counts = deliver_review_notices(conn, watch.item_id, now=current)
                conn.commit()
                result["delivered"] += counts["delivered"] + counts["queued"]
        except Exception as exc:  # noqa: BLE001 - one item must not stop the pass
            conn.rollback()
            errors.append(f"{render_item_ref(conn, watch.item_id)}: {exc}")
    if errors:
        result["errors"] = errors
    return result


__all__ = ["STALLED_SECONDS", "observe_review_requests", "read_with_app"]
