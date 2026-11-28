"""A launched walker admits a laneless item without a checkout; real lanes keep both pins."""

import pytest

from runtime.api.fixtures.backlog import insert_item, insert_item_worktree
from runtime.api.fixtures.session_holdings import insert_item_claim
from yoke_core.domain import qa_plan_execution_begin as begin_module
from yoke_core.domain import qa_plan_execution_cli
from yoke_core.domain.dash_execution import DASH_EVIDENCE_SECTION
from yoke_core.domain.item_json_sections import upsert_json_section
from yoke_core.domain.qa_case_source_lane import WalkLaneMoved, resolve_walk_lane
from yoke_core.domain.qa_walk_authority import WalkLaunch

ITEM = 5806
HOLDER = "claim-holder"
KEY = "a" * 64
SHA = "b" * 40


def _item(conn, *, evidence_sha=None):
    insert_item(conn, id=ITEM, workflow_id="dash")
    if evidence_sha is not None:
        upsert_json_section(
            conn, item_id=ITEM, section=DASH_EVIDENCE_SECTION,
            payload={"result_summary": "Done.", "commit_sha": evidence_sha}, ordering=180,
        )
    insert_item_claim(conn, HOLDER, ITEM)
    conn.commit()


def _lane(conn, tmp_path, branch, *, state="active", commit=SHA, role="implementation"):
    path = tmp_path / branch
    path.mkdir()
    lane = insert_item_worktree(
        conn, item_id=ITEM, branch=branch, path=str(path), state=state, lane_role=role,
        released_at=None if state == "active" else "2026-11-01T00:00:00Z",
    )
    conn.execute("UPDATE item_worktrees SET commit_sha=%s WHERE id=%s", (commit, lane["id"]))
    conn.commit()
    return str(path)


def walk(conn, *, branch=None, sha=None, session=HOLDER):
    return resolve_walk_lane(
        conn, item_id=ITEM, session_id=session, expected_branch=branch, expected_sha=sha,
    )


def test_laneless_item_admits_without_pins_or_with_its_evidence_sha(test_db):
    _item(test_db, evidence_sha=SHA)
    assert walk(test_db) == {"lane_path": None, "lane_commit_sha": SHA}
    assert walk(test_db, sha=SHA) == {"lane_path": None, "lane_commit_sha": SHA}
    with pytest.raises(WalkLaneMoved, match="no checkout lane"):
        walk(test_db, sha="c" * 40)


def test_laneless_item_without_evidence_admits_only_without_a_sha(test_db):
    _item(test_db)
    assert walk(test_db) == {"lane_path": None, "lane_commit_sha": None}
    with pytest.raises(WalkLaneMoved, match="no checkout lane"):
        walk(test_db, sha=SHA)


def test_real_lane_keeps_both_pins_and_admits_its_exact_receipt(test_db, tmp_path):
    _item(test_db, evidence_sha=SHA)
    path = _lane(test_db, tmp_path, "item-lane")
    for partial in ({}, {"sha": SHA}, {"branch": "item-lane"}):
        with pytest.raises(WalkLaneMoved, match="qa_lane_moved"):
            walk(test_db, **partial)
    assert walk(test_db, branch="item-lane", sha=SHA)["lane_path"] == path
    with pytest.raises(WalkLaneMoved, match="expected"):
        walk(test_db, branch="item-lane", sha="c" * 40)


def test_retired_lane_ambiguity_and_unauthorized_sessions_still_refuse(test_db, tmp_path):
    _item(test_db)
    _lane(test_db, tmp_path, "retired", state="released")
    for pins in ({}, {"branch": "retired", "sha": SHA}):
        with pytest.raises(WalkLaneMoved, match="qa_lane_moved"):
            walk(test_db, **pins)
    _lane(test_db, tmp_path, "worker-a", role="worker")
    _lane(test_db, tmp_path, "worker-b", role="worker")
    with pytest.raises(WalkLaneMoved, match="do not resolve to one authorized lane"):
        walk(test_db)
    for pins in ({}, {"branch": "worker-a", "sha": SHA}):
        with pytest.raises(WalkLaneMoved, match="qa_lane_moved"):
            walk(test_db, session="stranger", **pins)


class Admitted(Exception):
    pass


@pytest.fixture
def delegated(test_db, monkeypatch):
    """Keep the real launch shape; stop at roster preparation to read its checkout."""
    seen = {}
    monkeypatch.setattr(
        begin_module, "walk_launch",
        lambda conn, *, item_id, session_id: WalkLaunch(HOLDER, "reviewing-implementation", KEY)
        if session_id == "walker" else None,
    )
    monkeypatch.setattr(begin_module, "require_walk_claim", lambda *_a, **_k: None)

    def prepare(conn, **kwargs):
        seen.update(kwargs)
        raise Admitted

    monkeypatch.setattr(begin_module, "prepare_roster", prepare)

    def run(**pins):
        return begin_module.begin_plan_execution(
            test_db, item_id=ITEM, transition_id="reviewing-implementation",
            actor_id=None, session_id="walker", partition=KEY, **pins,
        )

    return run, seen


def test_delegated_begin_admits_a_laneless_item_without_a_checkout(test_db, delegated):
    run, seen = delegated
    _item(test_db, evidence_sha=SHA)
    with pytest.raises(Admitted):
        run()
    assert seen["checkout_path"] is None and seen["source_session_id"] == HOLDER
    with pytest.raises(Admitted):
        run(expected_sha=SHA)
    with pytest.raises(ValueError, match="delegates one item part|partition"):
        begin_module.begin_plan_execution(
            test_db, item_id=ITEM, transition_id="reviewing-implementation",
            actor_id=None, session_id="walker", partition="f" * 64,
        )


def test_delegated_begin_keeps_pinned_lane_admission(test_db, tmp_path, delegated):
    run, seen = delegated
    _item(test_db)
    path = _lane(test_db, tmp_path, "item-lane")
    with pytest.raises(WalkLaneMoved, match="qa_lane_moved"):
        run()
    with pytest.raises(Admitted):
        run(expected_branch="item-lane", expected_sha=SHA)
    assert seen["checkout_path"] == path


def test_cli_accepts_a_lone_sha_only_for_a_delegated_item_partition(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(qa_plan_execution_cli, "execute_plan", lambda **kw: calls.append(kw) or {})
    item = ["--item", "YOK-5806", "--transition", "reviewing-implementation"]
    with pytest.raises(SystemExit):
        qa_plan_execution_cli.run([*item, "--partition", KEY, "--expected-branch", "lane"])
    with pytest.raises(SystemExit):
        qa_plan_execution_cli.run([*item, "--expected-sha", SHA])
    assert "must be paired" in capsys.readouterr().err
    qa_plan_execution_cli.run([*item, "--partition", KEY, "--expected-sha", SHA])
    assert calls and calls[0]["expected_sha"] == SHA and calls[0]["expected_branch"] is None
