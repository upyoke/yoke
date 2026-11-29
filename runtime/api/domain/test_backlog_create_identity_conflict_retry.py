"""A create that loses the race for its id or ref chooses again.

Item creation picks ``MAX(id) + 1`` and the project's next sequence before it
inserts, so concurrent creates can choose the same values. The loser rolls
back and retries; any other uniqueness failure stays a real failure.
"""

from __future__ import annotations

import io
import os
import sqlite3
import threading
from unittest import mock

import pytest

from runtime.api.backlog_mutations_test_helpers import (
    _conn,
    _patch_externals,
    tmp_db,  # noqa: F401 — re-exported fixture
)
from runtime.api.qa_catalog_test_support import CATALOG_CASES
from yoke_core.domain import backlog, db_backend
from yoke_core.domain.backlog_queries import _get_next_id
from yoke_core.domain.item_entry_surface import ITEM_ENTRY_SURFACE_ENV
from yoke_core.domain.item_identity_conflict import is_item_identity_conflict
from yoke_core.domain.project_identity import allocate_project_sequence
from yoke_core.domain.qa_plan_management import create_plan, replace_plan_cases

OP = "yoke_core.domain.backlog_create_op"


def _plan(path: str) -> int:
    with _conn(path) as conn:
        plan = create_plan(conn, project="yoke", slug="race-plan", name="race-plan")
        replace_plan_cases(conn, plan_id=plan["id"], cases=[CATALOG_CASES[0]])
        conn.commit()
        return int(plan["id"])


def _file(path: str, title: str, plan_id: int) -> dict:
    with mock.patch.dict(
        os.environ, {"YOKE_DB": path, ITEM_ENTRY_SURFACE_ENV: "harness_skill"}
    ):
        return backlog.execute_create(
            title=title,
            workflow="dash",
            project="yoke",
            entry_surface="harness_skill",
            spec="Change the thing and run the plan.",
            workflow_posture={"verification": {"kind": "plan", "plan_id": plan_id}},
            out=io.StringIO(),
        )


def _items(path: str) -> list[tuple]:
    with _conn(path) as conn:
        rows = conn.execute(
            "SELECT id, project_sequence, title FROM items ORDER BY id"
        ).fetchall()
    return [tuple(row) for row in rows]


def _attachments(path: str, item_id: int) -> int:
    with _conn(path) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM qa_plan_item_attachments WHERE item_id = %s",
            (item_id,),
        ).fetchone()[0]


def _first_call_returns(real, stale):
    """Answer the first call with a value another create already took."""
    calls = []

    def choose(conn, *args):
        calls.append(args)
        return stale(conn, *args) if len(calls) == 1 else real(conn, *args)

    return choose, calls


def test_taken_id_and_ref_are_chosen_again(tmp_db):  # noqa: F811
    plan_id = _plan(tmp_db)
    with _patch_externals():
        first = _file(tmp_db, "First create", plan_id)
    assert first["success"] is True, first
    taken_id = int(first["item_id"])
    taken_seq = _items(tmp_db)[-1][1]
    next_id, id_calls = _first_call_returns(_get_next_id, lambda c: taken_id)
    next_seq, seq_calls = _first_call_returns(
        allocate_project_sequence, lambda c, p: taken_seq
    )

    with (
        _patch_externals(),
        mock.patch(f"{OP}._get_next_id", side_effect=next_id),
        mock.patch(f"{OP}.allocate_project_sequence", side_effect=next_seq),
        mock.patch(f"{OP}.time.sleep"),
    ):
        second = _file(tmp_db, "Second create", plan_id)

    assert second["success"] is True, second
    assert len(id_calls) == 2 and len(seq_calls) == 2
    created = _items(tmp_db)[-1]
    assert created == (int(second["item_id"]), taken_seq + 1, "Second create")
    assert second["public_ref"] == f"YOK-{taken_seq + 1}"
    assert _attachments(tmp_db, int(second["item_id"])) == 1
    assert _attachments(tmp_db, taken_id) == 1


def test_concurrent_creates_both_file_distinct_items(tmp_db):  # noqa: F811
    plan_id = _plan(tmp_db)
    before = len(_items(tmp_db))
    barrier = threading.Barrier(2, timeout=30)
    lock = threading.Lock()
    seen: dict[int, int] = {}

    def racing_next_id(conn):
        chosen = _get_next_id(conn)
        ident = threading.get_ident()
        with lock:
            seen[ident] = seen.get(ident, 0) + 1
            first = seen[ident] == 1
        if first:
            barrier.wait()  # both choose before either inserts
        return chosen

    results: dict[str, dict] = {}

    def run(title: str) -> None:
        results[title] = _file(tmp_db, title, plan_id)

    with (
        _patch_externals(),
        mock.patch(f"{OP}._get_next_id", side_effect=racing_next_id),
    ):
        threads = [threading.Thread(target=run, args=(t,)) for t in ("A", "B")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

    assert all(r["success"] for r in results.values()), results
    created = _items(tmp_db)[before:]
    assert sorted(row[2] for row in created) == ["A", "B"]
    assert len({row[0] for row in created}) == 2
    assert len({row[1] for row in created}) == 2
    assert sum(seen.values()) == 3  # exactly one create chose again
    refs = {r["public_ref"] for r in results.values()}
    assert refs == {f"YOK-{row[1]}" for row in created}
    for result in results.values():
        assert _attachments(tmp_db, int(result["item_id"])) == 1


def test_unrelated_unique_violation_is_not_retried(tmp_db):  # noqa: F811
    plan_id = _plan(tmp_db)
    before = _items(tmp_db)
    calls = []

    def duplicate_elsewhere(conn, **_kwargs):
        calls.append(1)
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS race_probe (k INT PRIMARY KEY)")
        conn.execute("INSERT INTO race_probe VALUES (1)")
        conn.execute("INSERT INTO race_probe VALUES (1)")

    with (
        _patch_externals(),
        mock.patch(
            "yoke_core.domain.item_posture_plan_attach.bind_filed_item_posture",
            side_effect=duplicate_elsewhere,
        ),
        pytest.raises(db_backend.integrity_error_types()) as raised,
    ):
        _file(tmp_db, "Doomed create", plan_id)

    assert not is_item_identity_conflict(raised.value)
    assert len(calls) == 1
    assert _items(tmp_db) == before


def test_exhausted_retries_refuse_by_name_and_file_nothing(tmp_db):  # noqa: F811
    plan_id = _plan(tmp_db)
    with _patch_externals():
        assert _file(tmp_db, "Holds the id", plan_id)["success"] is True
    before = _items(tmp_db)
    taken_id = before[-1][0]

    with (
        _patch_externals(),
        mock.patch(f"{OP}._get_next_id", return_value=taken_id),
        mock.patch(f"{OP}.time.sleep"),
    ):
        result = _file(tmp_db, "Always loses", plan_id)

    assert result["success"] is False
    assert "lost the race for a new item id or ref 3 times" in result["error"]
    assert "file the item again" in result["error"]
    assert _items(tmp_db) == before


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("UNIQUE constraint failed: items.id", True),
        ("UNIQUE constraint failed: items.project_id, items.project_sequence", True),
        ("UNIQUE constraint failed: qa_plan_item_attachments.item_id", False),
    ],
)
def test_sqlite_identity_conflicts_are_named_by_columns(message, expected):
    assert is_item_identity_conflict(sqlite3.IntegrityError(message)) is expected
