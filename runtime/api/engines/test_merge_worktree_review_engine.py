"""The review engine against a host that lags, a queue project and a stray request."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from yoke_contracts.review_request import MERGE_DONE, MERGED, OPEN, MergeAnswer, ReviewRequest
from yoke_core.domain.merge_context import MergeArgs, MergeContext
from yoke_core.engines import merge_worktree_review as engine

LANE = "a" * 40
OLD = "b" * 40
LANDED = "c" * 40
QUEUE = "yoke_core.domain.merge_queue_route_selection.project_declares_merge_queue"
REQUEST = ReviewRequest(
    provider="gh", number="7", url="https://h/pull/7", source="lane", target="main",
    head_sha=LANE, state=OPEN, approved_head=True, checks="passed", can_merge=True,
)


class Host:
    """Answers each read with the next state, then keeps the last."""

    def __init__(self, *reads, found=None, merged_sha=LANDED):
        self.reads, self.found, self.merged_sha, self.merges = list(reads), found, merged_sha, []

    def read(self, _number):
        return self.reads.pop(0) if len(self.reads) > 1 else self.reads[0]

    def find_open(self, _source, _target):
        return self.found

    def open_request(self, *_a, **_k):
        raise AssertionError("an open request is reused")

    def merge(self, number, head_sha, *, squash):
        self.merges.append(head_sha)
        return MergeAnswer(MERGE_DONE, "", self.merged_sha)


@pytest.fixture
def wired(monkeypatch):
    said = []
    monkeypatch.setattr(engine, "_sleep", lambda _s: None)
    monkeypatch.setattr(engine, "_mw", lambda: SimpleNamespace(
        _print=lambda text="", err=False: said.append(text)))
    monkeypatch.setattr(engine.git, "head_of", lambda *_a: LANE)
    monkeypatch.setattr(engine.receipts, "record_review_request", lambda *a, **k: "")
    monkeypatch.setattr("yoke_core.domain.qa_case_ci_lane.push_lane", lambda *a, **k: LANE)
    monkeypatch.setattr(engine.review, "prove", lambda root, request, sub, target: (
        request.merge_sha if request.state == MERGED else (_ for _ in ()).throw(
            engine.LandingUnverified("review_landing_unproven: open"))))
    monkeypatch.setattr("yoke_core.engines.merge_worktree_cleanup._post_merge_cleanup",
                        lambda ctx, **_k: 0)
    monkeypatch.setattr(QUEUE, lambda _p: (False, None))
    ctx = MergeContext(args=MergeArgs(branch="lane", target="main"), repo_root="/r",
                       worktree_path="/r/lane", project="p")
    return ctx, said


def _with_host(monkeypatch, host):
    monkeypatch.setattr(engine.review, "host_for", lambda _ctx: host)


def test_a_request_still_showing_the_old_head_after_the_push_is_waited_out(wired, monkeypatch):
    ctx, _ = wired
    host = Host(replace(REQUEST, head_sha=LANE), replace(REQUEST, state=MERGED, merge_sha=LANDED),
                found=replace(REQUEST, head_sha=OLD))
    _with_host(monkeypatch, host)
    assert engine.submit_review(ctx) == 0 and host.merges == [LANE]


def test_a_head_the_host_never_shows_waits_instead_of_refusing(wired, monkeypatch):
    ctx, said = wired
    _with_host(monkeypatch, Host(replace(REQUEST, head_sha=OLD), found=replace(REQUEST, head_sha=OLD)))
    assert engine.submit_review(ctx) == engine.review.REVIEW_WAITING_EXIT_CODE
    assert any(line.startswith("review_head_pending:") for line in said)
    assert not any("review_head_moved" in line for line in said)


def test_a_merge_the_host_reports_late_still_closes_on_the_fetched_proof(wired, monkeypatch):
    ctx, _ = wired
    host = Host(REQUEST, found=REQUEST)  # every later read still says open
    _with_host(monkeypatch, host)
    assert engine.submit_review(ctx) == 0
    assert ctx.review_landed_sha == LANDED


def test_only_a_recorded_request_resumes(wired, monkeypatch):
    ctx, _ = wired
    ctx.item_id = "X-1"
    _with_host(monkeypatch, Host(REQUEST, found=REQUEST))
    monkeypatch.setattr(engine.receipts, "load", lambda *a: None)
    assert engine.resume_review(ctx) is None  # opened by hand: tests run first


def test_a_queue_lane_keeps_an_approved_head_and_is_never_merged_directly(wired, monkeypatch):
    ctx, _ = wired
    host = Host(REQUEST, found=REQUEST)
    _with_host(monkeypatch, host)
    monkeypatch.setattr(QUEUE, lambda _p: (True, None))
    assert engine.resume_review(ctx) is None and ctx.keep_approved_head and not host.merges
    host.found = replace(REQUEST, approved_head=False)
    assert engine.resume_review(ctx) is None and not ctx.keep_approved_head
    monkeypatch.setattr(QUEUE, lambda _p: (False, "probe failed"))
    assert engine.resume_review(ctx) is None and not host.merges
