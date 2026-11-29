"""Where a review landing meets the rest of the merge: wait, close-out, queue, receipt."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from yoke_contracts.review_request import OPEN, ReviewHostError, ReviewRequest
from yoke_core.domain import item_merge_receipts as receipts
from yoke_core.domain import merge_queue_review_gate as gate
from yoke_core.domain import standalone_item_merge_review as answer
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from runtime.api.merge_queue_landing_test_helpers import land, wire_happy_path

HEAD = "a" * 40
WAIT_OUTPUT = (
    "Publishing lane for review...\n"
    "review_waiting: https://h/pull/7 waits for an approval of aaaaaaaaaaaa, the submitted "
    "commit. The item stays in review with its lane and claims held; rerun `yoke merge item "
    "X-1` once it is approved.\n"
    "YOKE_REVIEW_REQUEST=gh 7 https://h/pull/7\n"
)


def test_a_review_wait_is_a_landing_pending_outcome_with_its_request():
    outcome = answer.waiting_outcome(
        output=WAIT_OUTPUT, commit_sha=HEAD, touched=("a.py",), warnings=("earlier",)
    )
    assert outcome.ok and outcome.exit_code == 0 and outcome.landing_pending
    assert outcome.pr_num == "7" and outcome.commit_sha == HEAD
    assert outcome.warnings[0] == "earlier"
    assert outcome.warnings[1].startswith("review_waiting: https://h/pull/7")
    assert "YOKE_REVIEW_REQUEST" not in outcome.warnings[1]


def test_the_landed_commit_is_read_only_from_a_review_landing():
    assert answer.landed_sha("x\nYOKE_REVIEW_LANDED=" + "c" * 40 + "\n") == "c" * 40
    assert answer.landed_sha("Merged lane into main successfully.\n") == ""


def test_close_out_proves_a_squash_by_its_landed_commit(monkeypatch):
    from yoke_core.domain import standalone_item_merge_post_push as post_push

    proven = []
    monkeypatch.setattr(post_push.git, "has_remote", lambda _root: True)
    monkeypatch.setattr(post_push, "verified_target_sha",
                        lambda root, target, sha: proven.append(sha) or "t" * 40)
    monkeypatch.setattr(post_push, "verified_landing_identity",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no ancestry")))
    monkeypatch.setattr(post_push, "github_merge_enabled", lambda _p: True)
    monkeypatch.setattr(post_push, "observe_post_push_checks",
                        lambda *a: (_ for _ in ()).throw(AssertionError("host gated checks")))
    monkeypatch.setattr(post_push.receipts, "record", lambda *a: "")
    monkeypatch.setattr(post_push, "fast_forward_main_checkout", lambda *a: "")
    monkeypatch.setattr(
        "yoke_core.domain.standalone_item_merge.stamp_merged_at", lambda *a, **k: None
    )
    outcome = post_push.complete(
        item_id="X-1", branch="lane", target="main", repo_root="/r", project="p",
        authority="user", commit_sha=HEAD, touched=(), already=False,
        review_landed_sha="c" * 40,
    )
    assert outcome.ok and outcome.merge_sha == "c" * 40
    assert proven == ["c" * 40]


REQUEST = ReviewRequest(
    provider="yoke-app", number="41", url="https://h/pull/41", source="lane", target="main",
    head_sha=HEAD, state=OPEN, approved_head=True, review_required=False,
)


def _gate(monkeypatch, request, *, always=False):
    host = SimpleNamespace(read=lambda _n: request)
    monkeypatch.setattr(
        "yoke_core.domain.review_landing_app_api.app_review_host", lambda _ctx: host
    )
    monkeypatch.setattr(gate, "always_send_to_review", lambda _root: always)
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r")
    return gate.review_wait(ctx, "41", HEAD)


def test_the_queue_enters_only_once_review_approved_the_head(monkeypatch):
    assert _gate(monkeypatch, REQUEST) == ("", "")
    waiting, _ = _gate(monkeypatch, replace(REQUEST, approved_head=False, review_required=True))
    assert waiting.startswith("review_waiting:") and "nothing was queued" in waiting
    waiting, _ = _gate(monkeypatch, replace(REQUEST, approved_head=False), always=True)
    assert waiting.startswith("review_waiting:")
    waiting, _ = _gate(monkeypatch, replace(REQUEST, changes_requested=("bo",)))
    assert waiting.startswith("review_changes_requested: bo")
    # A branch that requires no review queues as before.
    assert _gate(monkeypatch, replace(REQUEST, approved_head=False)) == ("", "")


def test_an_unreadable_review_state_queues_nothing(monkeypatch):
    def unreadable(_ctx):
        raise ReviewHostError("review_request_unreadable", "GitHub could not be read")

    monkeypatch.setattr("yoke_core.domain.review_landing_app_api.app_review_host", unreadable)
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r")
    waiting, refusal = gate.review_wait(ctx, "41", HEAD)
    assert not waiting and refusal.startswith("review_request_unreadable:")


def test_a_queue_landing_waiting_on_review_arms_nothing(monkeypatch):
    from yoke_core.domain import merge_queue_route as route

    from runtime.api.merge_queue_landing_test_helpers import UNARMED

    wire_happy_path(monkeypatch, landing_states=[UNARMED])
    entered = []
    monkeypatch.setattr(route, "enter_merge_queue", lambda *a, **k: entered.append(a))
    monkeypatch.setattr(route, "review_wait", lambda *a: ("review_waiting: not yet", ""))
    outcome = land()
    assert outcome.ok and outcome.landing_pending and not entered
    assert "review_waiting: not yet" in outcome.warnings


def test_the_receipt_records_the_request_and_says_when_a_server_drops_it(monkeypatch):
    sent = []

    def respond(entry):
        def call(function_id, item_id, payload):
            sent.append(payload)
            return SimpleNamespace(success=True, error=None, result={"entry": entry})

        return call

    request = {"provider": "gh", "number": "7", "url": "u", "source": "lane",
               "target": "main", "submitted_sha": HEAD}
    monkeypatch.setattr(receipts, "_call", respond({"review_request": request}))
    assert receipts.record_review_request("X-1", branch="lane", target="main", request=request) == ""
    assert sent[-1]["review_request"] == request
    monkeypatch.setattr(receipts, "_call", respond({}))
    note = receipts.record_review_request("X-1", branch="lane", target="main", request=request)
    assert "predates review request records" in note and "next release" in note


def test_the_receipt_document_keeps_the_request_across_later_folds(monkeypatch):
    from yoke_core.domain import item_merge_receipt_document as document

    stored = {}
    monkeypatch.setattr(document.db_backend, "connection_is_postgres", lambda _c: False)
    monkeypatch.setattr(document, "read_json_section",
                        lambda conn, item_id, section: stored.get("doc"))
    monkeypatch.setattr(document, "upsert_json_section",
                        lambda conn, item_id, section, payload, ordering: stored.update(doc=payload))
    request = {"provider": "glab", "number": "3", "url": "u", "source": "lane",
               "target": "main", "submitted_sha": HEAD}
    document.record_entry(object(), item_id=1, branch="lane", target="main",
                          commit_sha=HEAD, review_request=request)
    entry = document.record_entry(object(), item_id=1, branch="lane", target="main",
                                  merge_sha="c" * 40)
    assert entry["review_request"] == request and entry["merge_sha"] == "c" * 40


def test_a_queue_project_lane_is_never_resumed_outside_its_queue(monkeypatch):
    from yoke_core.engines import merge_worktree_review as engine

    monkeypatch.setattr(engine.git, "head_of", lambda *_a: HEAD)
    monkeypatch.setattr(
        engine.review, "host_for",
        lambda _ctx: (_ for _ in ()).throw(AssertionError("host read for a queue lane")),
    )
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r",
                       project="p")
    for answer in ((True, None), (False, "probe failed")):
        monkeypatch.setattr(
            "yoke_core.domain.merge_queue_route_selection.project_declares_merge_queue",
            lambda _p, _answer=answer: _answer,
        )
        assert engine.resume_review(ctx) is None
