"""Watch each request an item waits on in review, and keep what it last said.

The item's merge receipt names the request a landing submitted
(:mod:`yoke_core.domain.item_merge_receipt_document`). While the item is not
terminal and that request has not merged, it is watched: the Yoke GitHub App's
requests by control-plane upkeep (:mod:`yoke_core.domain.review_watch_app`),
``gh`` and ``glab`` requests by a machine relay of the developer who opened
them (:mod:`yoke_core.domain.handlers.session_relay_review_checks`). Every
read lands here: it is compared with the last read
(:mod:`yoke_core.domain.review_watch_events`), what changed is queued as
notices, and the notices are delivered to the item's holder
(:mod:`yoke_core.domain.review_watch_delivery`).

The item's ``Review Watch`` section is the one owner of that state: the
request being watched, its last read and when, the current read failure,
the relay lease, and the notice queue. A notice nobody has received yet
stays queued there, which is how an item with no holder waits with its
notices for the next claimant.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping, Optional

from yoke_contracts.public_ref import format_item_ref
from yoke_contracts.review_request import MERGED, request_from_snapshot
from yoke_contracts.session_control.review_watch import REVIEW_CHECK_SECONDS
from yoke_contracts.timestamps import parse_instant

from yoke_core.domain import db_backend
from yoke_core.domain.item_json_sections import read_json_sections, upsert_json_section
from yoke_core.domain.schema_common import _table_exists
from yoke_core.domain.item_merge_receipt_document import (
    MERGE_RECEIPTS_SECTION,
    newest_first,
)
from yoke_core.domain.workflow_status_queries import exclude_terminal_items

REVIEW_WATCH_SECTION = "Review Watch"
REVIEW_WATCH_ORDERING = 196


def _p(conn: Any) -> str:
    return "%s" if db_backend.connection_is_postgres(conn) else "?"


@dataclass
class Watched:
    """One item's watched request and its stored watch state."""

    item_id: int
    project_id: int
    slug: str
    public_ref: str
    branch: str
    request: dict[str, str]
    state: dict[str, Any] = field(default_factory=dict)

    @property
    def provider(self) -> str:
        return str(self.request.get("provider") or "")

    @property
    def number(self) -> str:
        return str(self.request.get("number") or "")

    @property
    def where(self) -> str:
        return str(self.request.get("url") or f"request {self.number}")

    @property
    def command(self) -> str:
        return f"yoke merge item {self.branch or self.public_ref}"


def _identity(request: Mapping[str, Any]) -> tuple[str, str]:
    return str(request.get("provider") or ""), str(request.get("number") or "")


def _watched_entry(receipts: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """The newest receipt entry still waiting on its review request."""
    raw = receipts.get("receipts") if isinstance(receipts, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    for entry in newest_first(raw):
        request = entry.get("review_request")
        if not isinstance(request, Mapping) or not all(_identity(request)):
            continue
        if entry.get("merge_sha"):
            return None
        return entry
    return None


def watched_requests(
    conn: Any, project_ids: Iterable[int], *, item_ids: Iterable[int] | None = None
) -> list[Watched]:
    """Every non-terminal item in ``project_ids`` waiting on a review request.

    A request already read as merged is no longer watched: the holder was
    told, and close-out from the host's record is the merge command's work.
    """
    projects = tuple(sorted({int(value) for value in project_ids}))
    if not projects or not _table_exists(conn, "item_sections"):
        return []
    marker = _p(conn)
    slots = ",".join(marker for _ in projects)
    # Most polls find no receipt at all; answer those before resolving which
    # workflow stages are terminal.
    if conn.execute(
        "SELECT 1 FROM item_sections s JOIN items i ON i.id=s.item_id "
        f"WHERE s.section_name={marker} AND i.project_id IN ({slots}) LIMIT 1",
        (MERGE_RECEIPTS_SECTION, *projects),
    ).fetchone() is None:
        return []
    terminal_filter, terminal_params = exclude_terminal_items(conn)
    only = tuple(sorted({int(value) for value in item_ids or ()}))
    item_filter = f" AND i.id IN ({','.join(marker for _ in only)})" if only else ""
    rows = conn.execute(
        "SELECT i.id, i.project_id, i.project_sequence, p.slug, p.public_item_prefix, "
        "s.content FROM items i JOIN projects p ON p.id=i.project_id "
        "JOIN item_sections s ON s.item_id=i.id AND s.section_name="
        f"{marker} WHERE i.project_id IN ({','.join(marker for _ in projects)})"
        f"{item_filter} {terminal_filter} ORDER BY i.id",
        (MERGE_RECEIPTS_SECTION, *projects, *only, *terminal_params),
    ).fetchall()
    found: list[Watched] = []
    for row in rows:
        try:
            receipts = json.loads(row[5] or "{}")
        except (TypeError, ValueError):
            continue
        entry = _watched_entry(receipts)
        if entry is None:
            continue
        found.append(Watched(
            item_id=int(row[0]),
            project_id=int(row[1]),
            slug=str(row[3]),
            public_ref=format_item_ref(row[3], row[4], row[2]),
            branch=str(entry.get("branch") or ""),
            request={str(k): str(v or "") for k, v in entry["review_request"].items()},
        ))
    states = read_json_sections(
        conn, item_ids=[watch.item_id for watch in found], section=REVIEW_WATCH_SECTION
    )
    watching = []
    for watch in found:
        state = dict(states.get(watch.item_id) or {})
        if _identity(state.get("request") or {}) != _identity(watch.request):
            # A new request starts a new watch; its notices start empty too
            # except the ones still owed to a holder.
            state = {"notices": _undelivered(state)}
        state["request"] = dict(watch.request)
        watch.state = state
        seen = request_from_snapshot(state.get("seen"))
        if seen is not None and seen.state == MERGED:
            continue
        watching.append(watch)
    return watching


def _undelivered(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(notice) for notice in state.get("notices") or ()
        if isinstance(notice, Mapping) and not notice.get("delivered")
    ]


def _instant(value: Any) -> Optional[datetime]:
    if value in (None, ""):
        return None
    try:
        return parse_instant(value)
    except (TypeError, ValueError):
        return None


def is_due(watch: Watched, now: datetime) -> bool:
    read_at = _instant(watch.state.get("read_at"))
    error_at = _instant((watch.state.get("read_error") or {}).get("at"))
    last = max((when for when in (read_at, error_at) if when is not None), default=None)
    return last is None or now - last >= timedelta(seconds=REVIEW_CHECK_SECONDS)


def lease_live(watch: Watched, now: datetime) -> bool:
    lease = watch.state.get("lease") or {}
    expires = _instant(lease.get("expires_at"))
    return expires is not None and expires > now


def lock_item(conn: Any, item_id: int) -> None:
    """Serialize writes to one item's watch state (Postgres row lock)."""
    if db_backend.connection_is_postgres(conn):
        conn.execute("SELECT id FROM items WHERE id=%s FOR UPDATE", (int(item_id),))


def save(conn: Any, watch: Watched) -> None:
    upsert_json_section(
        conn,
        item_id=watch.item_id,
        section=REVIEW_WATCH_SECTION,
        payload=watch.state,
        ordering=REVIEW_WATCH_ORDERING,
    )


def reload(conn: Any, watch: Watched) -> Optional[Watched]:
    """``watch`` re-read under its item's lock, or ``None`` if no longer watched."""
    lock_item(conn, watch.item_id)
    fresh = watched_requests(conn, [watch.project_id], item_ids=[watch.item_id])
    return fresh[0] if fresh else None


__all__ = [
    "REVIEW_WATCH_ORDERING",
    "REVIEW_WATCH_SECTION",
    "Watched",
    "is_due",
    "lease_live",
    "lock_item",
    "reload",
    "save",
    "watched_requests",
]
