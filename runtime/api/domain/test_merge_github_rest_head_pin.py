"""The REST PR merge is pinned to the candidate commit CI verified."""

from __future__ import annotations

import pytest

from runtime.api.merge_worktree_pr_checks_test_helpers_test_support import _stub_ctx

CANDIDATE = "c0ffee0000000000000000000000000000000001"
MOVED = "bad0000000000000000000000000000000000002"


class _Resp:
    def __init__(self, body):
        self.status = 200
        self.headers: dict = {}
        self.body = body


def _ctx(candidate=CANDIDATE):
    ctx = _stub_ctx(item_id="5804", branch="YOK-5804")
    ctx.project = "yoke"
    ctx.candidate_head_sha = candidate
    return ctx


def _arm_auth(monkeypatch, module):
    from yoke_core.domain.project_github_auth import ProjectGithubAuth

    monkeypatch.setattr(
        module, "resolve_auth",
        lambda *_a, **_kw: ProjectGithubAuth(project="yoke", repo="o/r", token="t"),
    )


@pytest.fixture
def merge_requests(monkeypatch):
    """Record every PUT /merge body; answer from a queued script."""
    from yoke_core.engines import merge_worktree_pr_merge as module

    _arm_auth(monkeypatch, module)
    sent: list[dict] = []
    script: list = []

    def _fake(req, *, token, timeout_seconds=30.0):
        sent.append(dict(req.body))
        answer = script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _Resp(answer)

    monkeypatch.setattr(module, "request_with_retry", _fake)
    return sent, script


def test_matching_head_merges_with_sha_pin(merge_requests) -> None:
    from yoke_core.engines.merge_worktree_pr_merge import merge_pr

    sent, script = merge_requests
    script.append({"merged": True})
    assert merge_pr(_ctx(), "42", CANDIDATE).success
    assert sent == [{"merge_method": "merge", "sha": CANDIDATE}]


def test_moved_head_refuses_without_merging(merge_requests) -> None:
    from yoke_core.domain.gh_rest_transport import RestTransportError
    from yoke_core.engines.merge_worktree_pr_merge import merge_pr

    _sent, script = merge_requests
    script.append(RestTransportError(
        "HTTP 409: Head branch was modified", status=409,
        body='{"message": "Head branch was modified."}',
    ))
    outcome = merge_pr(_ctx(), "42", CANDIDATE)
    assert not outcome.success
    assert outcome.retryable_signature is None
    assert "no longer the verified candidate" in outcome.error_detail
    assert "nothing was merged" in outcome.error_detail


def test_missing_head_refuses_before_any_request(merge_requests) -> None:
    from yoke_core.engines.merge_worktree_pr_merge import (
        run_pr_merge_with_retry_guard,
    )

    sent, _script = merge_requests
    outcome = run_pr_merge_with_retry_guard(
        "42", "https://example/pull/42", _ctx(candidate=None), lambda *a, **k: None,
    )
    assert not outcome.success
    assert "no verified candidate commit" in outcome.error_detail
    assert sent == []


def test_retry_reuses_the_same_pin(monkeypatch, merge_requests) -> None:
    from yoke_core.domain.gh_rest_transport import RestUnprocessableError
    from yoke_core.domain.merge_github_rest import PrMergeStateResult
    from yoke_core.engines import merge_worktree_pr_merge as module

    sent, script = merge_requests
    script.append(RestUnprocessableError(
        "HTTP 422: Base branch was modified", status=422,
        body="Base branch was modified. Review and try the merge again.",
    ))
    script.append({"merged": True})
    monkeypatch.setattr(
        module, "get_pr_merge_state",
        lambda *_a, **_kw: (PrMergeStateResult("clean", "true"), None),
    )
    emitted: list = []
    outcome = module.run_pr_merge_with_retry_guard(
        "42", "https://example/pull/42", _ctx(),
        lambda name, **kw: emitted.append((name, kw)),
    )
    assert outcome.success
    assert [body["sha"] for body in sent] == [CANDIDATE, CANDIDATE]
    retried = next(kw for name, kw in emitted if name == "MergePullRequestMergeRetried")
    assert retried["context"]["head_sha"] == CANDIDATE


@pytest.mark.parametrize(
    ("candidate", "reported", "expected_sha", "error_fragment"),
    [
        (CANDIDATE, CANDIDATE, CANDIDATE, None),
        (CANDIDATE, MOVED, "", "head moved"),
        (None, CANDIDATE, "", "no candidate commit"),
    ],
    ids=["matching", "moved", "missing"],
)
def test_verification_read_agrees_with_candidate(
    monkeypatch, candidate, reported, expected_sha, error_fragment,
) -> None:
    from yoke_core.engines import merge_worktree_ci_rest as module

    _arm_auth(monkeypatch, module)
    monkeypatch.setattr(
        module, "request_with_retry",
        lambda *_a, **_kw: _Resp({"head": {"sha": reported}}),
    )
    head_sha, err = module.get_verified_pr_head(_ctx(candidate=candidate), "42")
    assert head_sha == expected_sha
    if error_fragment is None:
        assert err is None
    else:
        assert error_fragment in err


def test_moved_head_during_ci_never_reaches_merge(monkeypatch, capsys) -> None:
    """The engine pins the pushed commit; a moved head fails CI and the merge."""
    from runtime.api.merge_worktree_pr_checks_test_support import (
        _arm_pr_merge_environment,
    )
    from yoke_core.engines import merge_worktree_ci, merge_worktree_ci_rest
    from yoke_core.engines import merge_worktree_pr
    from yoke_core.engines.merge_worktree_ci import _wait_for_ci

    emitted = _arm_pr_merge_environment(
        monkeypatch, ci_outcome=None, test_results="", head_sha=CANDIDATE,
    )
    monkeypatch.setattr(merge_worktree_pr, "_wait_for_ci", _wait_for_ci)
    monkeypatch.setattr(
        merge_worktree_ci_rest, "get_pr_head_sha", lambda *_a, **_kw: (MOVED, None),
    )
    monkeypatch.setattr(
        merge_worktree_ci, "get_check_runs", merge_worktree_ci_rest.get_check_runs,
    )
    merged: list = []
    monkeypatch.setattr(
        merge_worktree_pr, "run_pr_merge_with_retry_guard",
        lambda *a, **k: merged.append(a),
    )
    ctx = _ctx(candidate=None)
    assert merge_worktree_pr.do_pr_merge(ctx) == 1
    assert ctx.candidate_head_sha == CANDIDATE
    assert merged == []
    assert "MergePullRequestCiFailed" in [name for name, _kw in emitted]
    assert "head moved: expected candidate c0ffee000000" in capsys.readouterr().err
