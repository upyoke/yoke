"""Recognize a new item losing the race for its chosen identity.

Item creation picks ``MAX(id) + 1`` and the project's next sequence, then
inserts. Two concurrent creates can pick the same values; the loser's insert
fails on one of the ``items`` identity keys and should choose again. Any other
uniqueness failure is a real defect and must not be retried.
"""

from __future__ import annotations

import sqlite3

from yoke_contracts.refusal_recovery import compose_refusal

# Postgres names of the unique keys that hold an item's identity: the primary
# key and the per-project sequence (the table constraint and its twin index).
ITEM_IDENTITY_CONSTRAINTS = frozenset(
    {
        "items_pkey",
        "items_project_id_project_sequence_key",
        "idx_items_project_sequence",
    }
)

# SQLite reports the violated columns instead of a constraint name.
_SQLITE_IDENTITY_MESSAGES = (
    "UNIQUE constraint failed: items.id",
    "UNIQUE constraint failed: items.project_id, items.project_sequence",
)


def is_item_identity_conflict(exc: BaseException) -> bool:
    """Whether *exc* is another create taking this item's id or sequence."""
    if isinstance(exc, sqlite3.IntegrityError):
        return str(exc) in _SQLITE_IDENTITY_MESSAGES
    import psycopg

    diag = getattr(exc, "diag", None)
    return (
        isinstance(exc, psycopg.errors.UniqueViolation)
        and diag is not None
        and diag.table_name == "items"
        and diag.constraint_name in ITEM_IDENTITY_CONSTRAINTS
    )


def identity_conflict_refusal(last_attempt: int) -> str:
    """Name the refusal when every attempt lost the identity race."""
    attempts = last_attempt + 1
    return compose_refusal(
        f"Item creation lost the race for a new item id or ref {attempts} times "
        "in a row to concurrent creates; nothing was filed.",
        recovery="file the item again; the next attempt chooses a fresh id.",
    )


__all__ = [
    "ITEM_IDENTITY_CONSTRAINTS",
    "identity_conflict_refusal",
    "is_item_identity_conflict",
]
