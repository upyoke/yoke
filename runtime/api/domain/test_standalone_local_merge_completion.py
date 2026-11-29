"""A credential-free local landing completes the item's real close-out path."""

from __future__ import annotations

from runtime.api.fixtures.dispatch_actor import register_session_actor

from yoke_core.domain.item_ref_resolution import resolve_item_ref

import json
from types import SimpleNamespace

import pytest

from runtime.api.domain.standalone_merge_simulation_support import (
    git,
    stub_candidate_review,
)
from runtime.api.engines.local_merge_test_support import (
    make_local_checkout,
    assert_landed_clean,
)
from runtime.api.fixtures.backlog_inserts import insert_item
from yoke_core.domain import standalone_item_merge_cli as cli
from yoke_core.domain import standalone_item_merge_verify as verify
from yoke_core.domain import standalone_item_merge_close_out_transition as transition
from yoke_core.domain import merge_queue_route_selection as selection
from yoke_core.domain import dash_execution, project_identity
from yoke_core.domain.standalone_item_merge_release_status import CloseOutRoute
from yoke_core.domain.handlers.lifecycle_transition import handle_transition
from yoke_contracts.api.function_call import FunctionCallRequest
from yoke_core.domain.work_claim_targets import make_item_target
from runtime.api.domain.merge_route_gate_stubs import admit_route_gates


@pytest.mark.parametrize("layout", ["tracking-ref", "unfetched-remote", "no-remote"])
def test_local_merge_item_closes_only_with_target_ancestry_proof(
    monkeypatch,
    tmp_path,
    test_db,
    layout,
    capsys,
):
    repo, lane, _ctx = make_local_checkout(monkeypatch, tmp_path, layout)
    source = git(lane, "rev-parse", "HEAD")
    main_before = git(repo, "rev-parse", "main")
    monkeypatch.setattr(
        cli.merge_domain.receipts, "record_failure", lambda *_a, **_kw: ""
    )
    item_id = 7
    session_id = "local-merge-test"
    insert_item(
        test_db,
        id=item_id,
        workflow_id="dash",
        project="local-project",
        status="reviewing-implementation",
        architecture_impact="none",
        # The relay that stamps the landing is not wired here; the release
        # wait's merge-record gate reads this recorded landing instead.
        merged_at="2026-01-01T00:00:00Z",
    )
    test_db.execute(
        "UPDATE projects SET public_item_prefix='LOC' WHERE slug='local-project'"
    )
    ref = project_identity.render_item_ref(test_db, item_id)
    target = make_item_target(item_id)
    register_session_actor(test_db, session_id)
    test_db.execute(
        "INSERT INTO work_claims (session_id, target_kind, scope, claim_type, claimed_at, last_heartbeat) "
        "VALUES (%s, %s, %s, 'exclusive', %s, %s)",
        (
            session_id,
            target.kind,
            target.scope_json(),
            "2026-01-01T00:00:00Z",
            "2026-01-01T00:00:00Z",
        ),
    )
    test_db.commit()
    item = {
        "id": item_id,
        "public_ref": ref,
        "status": "reviewing-implementation",
        "workflow": {"id": "dash"},
        "project": {"slug": "local-project"},
        "worktrees": [{"branch": "finished", "path": str(lane), "commit_sha": source}],
    }
    monkeypatch.setattr(cli, "_resolve_item", lambda *_a: (item, ""))
    monkeypatch.setattr(cli, "_resolve_checkout", lambda *_a: (repo, "main"))
    admit_route_gates(monkeypatch)
    monkeypatch.setattr(cli, "_session_holds_claim", lambda *_a: "")
    monkeypatch.setattr(cli.close_out.terminal.recovery, "claim_error", lambda *_a: "")
    monkeypatch.setattr(verify, "qa_preflight", lambda *_a, **_k: (source, ""))
    stub_candidate_review(monkeypatch)
    monkeypatch.setattr(
        selection, "project_declares_merge_queue", lambda *_a, **_k: (False, None)
    )
    monkeypatch.setattr(cli.merge_domain, "sync_item_to_github", lambda *_a: None)
    monkeypatch.setattr(
        cli.release_flow, "continue_prepared_release", lambda **_k: (None, "")
    )
    monkeypatch.setattr(
        transition,
        "close_out_route",
        lambda *_a, **_k: CloseOutRoute(
            stages=("release", "done"), delivery_discharged=True
        ),
    )
    monkeypatch.setattr(cli.pending, "clear_after_close_out", lambda *_a: "")

    monkeypatch.setattr(cli, "record_terminal_lane_close_out", lambda *_a, **_k: None)
    transitions = []

    def lifecycle_dispatch(*, function_id, payload, target, **_kwargs):
        assert function_id == "lifecycle.transition.execute"
        target = target.model_copy(
            update={"item_id": resolve_item_ref(test_db, target.public_ref)}
        )
        result = handle_transition(
            FunctionCallRequest(
                function=function_id,
                version="v1",
                target=target,
                payload=payload,
                actor={"actor_id": "op", "session_id": session_id},
            )
        )
        transitions.append(payload["target_status"])
        return SimpleNamespace(
            success=result.primary_success,
            result=result.result_payload,
            error=result.error,
        )

    def evidence_dispatch(*, function_id, payload, **_kwargs):
        if function_id == "items.detail.get":
            row = test_db.execute(
                "SELECT status FROM items WHERE id = %s", (item_id,)
            ).fetchone()
            return SimpleNamespace(
                success=True,
                result={"item": {"status": row[0], "public_ref": ref}},
                error=None,
            )
        assert function_id == "direct_workflow.dash.evidence"
        dash_execution.record_dash_evidence(test_db, item_id=item_id, **payload)
        return SimpleNamespace(success=True, result={}, error=None)

    monkeypatch.setattr(cli.close_out.terminal, "call_dispatcher", lifecycle_dispatch)
    monkeypatch.setattr(cli.evidence, "call_dispatcher", evidence_dispatch)
    exit_code = cli.run(
        [
            ref,
            "--session-id",
            session_id,
            "--result",
            "merged locally",
            "--verification",
            "credential-free Git ancestry and clean trees",
            "--json",
        ]
    )
    if layout != "no-remote":
        assert exit_code == 1
        assert not transitions
        stdout = capsys.readouterr().out
        refused = json.loads(stdout[stdout.index("{\n") :])["error"]
        # The host never accepted the push: nothing local moved.
        if layout == "tracking-ref":
            assert "direct_push_failed:" in refused
        assert "No fixture credentials" in refused
        assert f"yoke merge item {ref}" in refused
        assert git(repo, "rev-parse", "main") == main_before
        assert lane.is_dir()
        return
    assert exit_code == 0
    source = git(lane, "rev-parse", "HEAD")
    # Engine progress precedes the JSON envelope on stdout.
    captured = capsys.readouterr()
    stdout = captured.out
    envelope = json.loads(stdout[stdout.index('{\n  "already_merged"') :])
    assert envelope["status"] == "done"
    assert envelope["evidence_recorded"] is True
    assert envelope["published"] is False
    assert envelope.get("error", "") == ""
    assert (
        "not pushed because GitHub is not connected" in envelope["publication_message"]
    )
    assert envelope["publication_message"] in captured.err
    assert transitions == ["release", "done"]
    assert (
        test_db.execute("SELECT status FROM items WHERE id=%s", (item_id,)).fetchone()[
            0
        ]
        == "done"
    )
    assert dash_execution.evaluate_dash_evidence(test_db, item_id).satisfied
    assert_landed_clean(repo, lane, source)
