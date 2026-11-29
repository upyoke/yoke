"""Durable item-owned merge receipts survive branch and lane retirement.

The item's structured section retains implementation and contributed commits,
changed files, merge identity, and checks. Writes fold into the same entry so
retries preserve earlier facts. A completed merge settles the entry's current
failure; readers use this document for cleanup, QA and delivery attribution.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional, Sequence
from yoke_contracts.timestamps import parse_instant

from yoke_core.domain import db_backend
from yoke_core.domain.db_helpers import iso8601_now
from yoke_core.domain.item_json_sections import read_json_section, upsert_json_section
from yoke_core.domain.json_helper import loads_text
from yoke_core.domain.schema_common import _table_exists

MERGE_RECEIPTS_SECTION = "Merge Receipts"
MERGE_RECEIPTS_ORDERING = 195

ENTRIES_KEY = "receipts"
#: Commits an operator attested to the item after its landing omitted them.
ATTESTED_COMMITS_KEY = "attested_commits"
#: Bounded so a stderr dump cannot grow the item document without limit.
_REASON_LIMIT = 1024


def entry_key(branch: str, target: str) -> str:
    """The merge identity one entry is stored under."""
    return f"{branch}::{target}"


def _placeholder(conn: Any) -> str:
    return "%s" if db_backend.connection_is_postgres(conn) else "?"


def _entries(document: Optional[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    raw = (document or {}).get(ENTRIES_KEY)
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): dict(value)
        for key, value in raw.items()
        if isinstance(value, Mapping)
    }


def read_entries(conn: Any, item_id: int) -> dict[str, dict[str, Any]]:
    """Every merge entry recorded on ``item_id``, keyed by merge identity."""
    return _entries(
        read_json_section(conn, item_id=int(item_id), section=MERGE_RECEIPTS_SECTION)
    )


def newest_first(
    entries: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Order by each present instant, leaving absent clocks last.
    Stored JSON sorts keys, so insertion order cannot prove clock order.
    """
    return sorted(
        (dict(entry) for entry in entries.values()),
        key=lambda entry: (
            (stamp := entry.get("updated_at")) is not None,
            parse_instant(stamp) if stamp is not None else None,
        ),
        reverse=True,
    )


def _clean_paths(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _clean_check_runs(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, (list, tuple)):
        return []
    runs: list[dict[str, str]] = []
    for raw in value:
        if not isinstance(raw, Mapping):
            continue
        run = {
            key: str(raw.get(key) or "").strip()
            for key in ("name", "status", "conclusion", "url")
        }
        if run["name"]:
            runs.append(run)
    return runs


def build_failure(
    *,
    label: str,
    phase: str = "",
    reason: str = "",
) -> dict[str, str]:
    """One merge attempt's failure, as the document stores it."""
    return {
        "label": str(label or "merge failed").strip() or "merge failed",
        "phase": str(phase or "").strip(),
        "reason": str(reason or "").strip()[:_REASON_LIMIT],
        "recorded_at": iso8601_now(),
    }


def record_entry(
    conn: Any,
    *,
    item_id: int,
    branch: str,
    target: str,
    commit_sha: str = "",
    merge_sha: str = "",
    touched_files: Sequence[str] = (),
    check_runs: Sequence[Mapping[str, Any]] = (),
    contributed_commits: Sequence[str] = (),
    failure: Optional[Mapping[str, Any]] = None,
    settled: bool = False,
    review_request: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Fold one merge's facts into its entry and return the stored entry.

    Empty values retain known facts. A new landing archives the previous
    identity; worker enrichment folds into the current one. Landing clears failure.
    """
    # Serialize document folds with observer landing stamps and worker enrichment.
    if db_backend.connection_is_postgres(conn):
        conn.execute("SELECT id FROM items WHERE id=%s FOR UPDATE", (int(item_id),))
    entries = read_entries(conn, item_id)
    key = entry_key(branch, target)
    entry = dict(entries.get(key) or {})
    if entry.get("merge_sha") and (
        (commit_sha and commit_sha != entry.get("commit_sha"))
        or (merge_sha and merge_sha != entry["merge_sha"])
    ):
        entries[f"{key}::{entry['merge_sha']}"] = entry
        entry = {}
    entry["branch"] = branch
    entry["target"] = target
    entry["commit_sha"] = str(commit_sha or entry.get("commit_sha") or "")
    entry["merge_sha"] = str(merge_sha or entry.get("merge_sha") or "")
    entry["touched_files"] = _clean_paths(touched_files) or _clean_paths(
        entry.get("touched_files")
    )
    entry["check_runs"] = _clean_check_runs(check_runs) or _clean_check_runs(
        entry.get("check_runs")
    )
    entry["contributed_commits"] = _clean_paths(contributed_commits) or _clean_paths(
        entry.get("contributed_commits")
    )
    if review_request:
        entry["review_request"] = {str(k): str(v or "").strip() for k, v in review_request.items()}
    if settled or entry["merge_sha"]:
        entry.pop("failure", None)
    elif failure is not None:
        entry["failure"] = dict(failure)
    entry["updated_at"] = iso8601_now()
    entries[key] = entry
    upsert_json_section(
        conn,
        item_id=int(item_id),
        section=MERGE_RECEIPTS_SECTION,
        payload={ENTRIES_KEY: entries},
        ordering=MERGE_RECEIPTS_ORDERING,
    )
    return entry


def find_entry(
    conn: Any,
    item_id: int,
    *,
    branch: str,
    target: str = "",
    landed_only: bool = False,
) -> Optional[dict[str, Any]]:
    """Newest branch entry; optional target and completed-landing filters."""
    for entry in newest_first(read_entries(conn, item_id)):
        if str(entry.get("branch") or "") != branch:
            continue
        if target and str(entry.get("target") or "") != target:
            continue
        if landed_only and not entry.get("merge_sha"):
            continue
        return entry
    return None


def landing_shas(conn: Any, item_id: int) -> list[str]:
    """The implementation and merge commits this item's newest receipt names."""
    commit_sha = ""
    merge_sha = ""
    for entry in newest_first(read_entries(conn, item_id)):
        commit_sha = commit_sha or str(entry.get("commit_sha") or "").strip()
        merge_sha = merge_sha or str(entry.get("merge_sha") or "").strip()
    return [commit_sha, merge_sha]


def merge_shas(conn: Any, item_id: int) -> list[str]:
    """Every merge commit this item's receipts recorded, newest write first.

    :func:`landing_shas` answers "what did this item's newest landing name",
    which is the identity a gate compares. Counting landings is a different
    question: an item that merged more than once merged more than once, and
    an entry still carrying only its pre-merge commit has not landed at all,
    so it is not one of them.
    """
    shas: list[str] = []
    for entry in newest_first(read_entries(conn, item_id)):
        sha = str(entry.get("merge_sha") or "").strip()
        if sha and sha not in shas:
            shas.append(sha)
    return shas


def _documents_for(
    conn: Any,
    sql: str,
    params: Sequence[Any],
) -> list[tuple[int, dict[str, dict[str, Any]]]]:
    documents: list[tuple[int, dict[str, dict[str, Any]]]] = []
    for row in conn.execute(sql, tuple(params)).fetchall():
        item_id = int(row["item_id"] if hasattr(row, "keys") else row[0])
        raw = row["content"] if hasattr(row, "keys") else row[1]
        try:
            parsed = loads_text(str(raw))
        except (TypeError, ValueError):
            continue
        entries = _entries(parsed if isinstance(parsed, Mapping) else None)
        if entries:
            documents.append((item_id, entries))
    return documents


def current_failures(conn: Any, item_ids: Sequence[int]) -> dict[int, str]:
    """The label of each item's current merge failure, when it has one.

    An identity whose merge landed carries no failure, so an item shows up
    here only while a merge attempt on it is unresolved.
    """
    if not item_ids or not _table_exists(conn, "item_sections"):
        return {}
    marker = _placeholder(conn)
    sql = (
        "SELECT item_id,content FROM item_sections "
        "WHERE section_name = "
        + marker
        + " AND item_id IN ("
        + ",".join(marker for _ in item_ids)
        + ")"
    )
    failures: dict[int, str] = {}
    for item_id, entries in _documents_for(
        conn, sql, (MERGE_RECEIPTS_SECTION, *(int(i) for i in item_ids))
    ):
        for entry in newest_first(entries):
            failure = entry.get("failure")
            if isinstance(failure, Mapping):
                failures[item_id] = str(failure.get("label") or "merge failed")
                break
    return failures


def merge_shas_for_items(
    conn: Any,
    item_ids: Sequence[int],
) -> dict[int, list[str]]:
    """:func:`merge_shas` for many items, in one read.

    A roster asks this of every card it draws, and the receipts all live in
    one table, so asking per item spent a round trip and a schema probe each
    to assemble what a single statement returns. Items with no receipt are
    absent, which every caller already reads as no recorded merge.
    """
    if not item_ids or not _table_exists(conn, "item_sections"):
        return {}
    marker = _placeholder(conn)
    sql = (
        "SELECT item_id,content FROM item_sections "
        "WHERE section_name = "
        + marker
        + " AND item_id IN ("
        + ",".join(marker for _ in item_ids)
        + ")"
    )
    by_item: dict[int, list[str]] = {}
    for item_id, entries in _documents_for(
        conn, sql, (MERGE_RECEIPTS_SECTION, *(int(i) for i in item_ids))
    ):
        shas: list[str] = []
        for entry in newest_first(entries):
            sha = str(entry.get("merge_sha") or "").strip()
            if sha and sha not in shas:
                shas.append(sha)
        by_item[item_id] = shas
    return by_item


def merge_identities(conn: Any, project_id: int) -> Iterable[tuple[int, str]]:
    """Every ``(item_id, sha)`` this project's receipts recorded.

    The merge commit, the implementation commit, every commit the landing
    contributed, and every commit an operator attested to the item are all
    yielded: a release range may contain any of them, and only the receipt
    binds them to the item.
    """
    marker = _placeholder(conn)
    sql = (
        "SELECT s.item_id,s.content FROM item_sections s "
        "JOIN items i ON i.id = s.item_id "
        "WHERE i.project_id = " + marker + " AND s.section_name = " + marker
    )
    for item_id, entries in _documents_for(
        conn, sql, (int(project_id), MERGE_RECEIPTS_SECTION)
    ):
        for entry in entries.values():
            shas = [entry.get("merge_sha"), entry.get("commit_sha")]
            shas += _clean_paths(entry.get("contributed_commits"))
            shas += [
                attested.get("commit_sha")
                for attested in entry.get(ATTESTED_COMMITS_KEY) or []
                if isinstance(attested, Mapping)
            ]
            for sha in shas:
                if str(sha or "").strip():
                    yield item_id, str(sha).strip()


__all__ = [
    "ATTESTED_COMMITS_KEY",
    "ENTRIES_KEY",
    "MERGE_RECEIPTS_ORDERING",
    "MERGE_RECEIPTS_SECTION",
    "build_failure",
    "current_failures",
    "entry_key",
    "find_entry",
    "landing_shas",
    "merge_identities",
    "merge_shas",
    "merge_shas_for_items",
    "newest_first",
    "read_entries",
    "record_entry",
]
