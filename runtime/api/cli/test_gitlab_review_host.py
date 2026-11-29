"""GitLab merge requests as a review host, through the developer's glab."""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_cli.config.gitlab_repository_selection import GitLabRepository
from yoke_cli.config.gitlab_review_host import GitLabReviewHost
from yoke_contracts.review_request import (
    CHECKS_FAILED,
    CHECKS_PASSED,
    CHECKS_PENDING,
    MERGED,
    MERGE_DONE,
    MERGE_HEAD_MOVED,
    MERGE_NOT_ALLOWED,
    MERGE_REFUSED,
    OPEN,
    ReviewHostError,
)

HEAD = "a" * 40
SQUASH = "c" * 40
REPO = GitLabRepository(host="gitlab.example.com", path="group/sub/widgets")
BASE = "projects/group%2Fsub%2Fwidgets/merge_requests"


def _detail(**changes):
    detail = {
        "iid": 3, "web_url": "https://gitlab.example.com/group/sub/widgets/-/merge_requests/3",
        "state": "opened", "source_branch": "lane", "target_branch": "main", "sha": HEAD,
        "detailed_merge_status": "mergeable", "has_conflicts": False, "draft": False,
        "user": {"can_merge": True}, "squash": False, "squash_on_merge": False,
        "merge_commit_sha": None, "squash_commit_sha": None,
        "head_pipeline": {"id": 9, "status": "success", "sha": HEAD, "web_url": ""},
    }
    detail.update(changes)
    return detail


class Glab:
    """Answers ``glab api --include`` by method and endpoint."""

    def __init__(self, detail=None, *, approved_at="2026-11-29T12:00:00Z",
                 pushed_at="2026-11-29T11:00:00Z", approvers=("rev",), answers=None):
        self.calls = []
        self.answers = {
            ("GET", f"{BASE}/3"): (200, detail or _detail()),
            ("GET", f"{BASE}/3/approvals"): (200, {"approved_by": [
                {"user": {"username": name}} for name in approvers]}),
            ("GET", f"{BASE}/3/versions"): (200, [
                {"head_commit_sha": HEAD, "created_at": pushed_at}]),
            ("GET", f"{BASE}/3/notes?sort=desc&order_by=created_at&per_page=100"): (200, [
                {"system": True, "body": "approved this merge request",
                 "author": {"username": "rev"}, "created_at": approved_at}]),
        }
        self.answers.update(answers or {})

    def __call__(self, argv, **kwargs):
        method, path = argv[6], argv[7]
        self.calls.append((method, path, kwargs.get("input")))
        status, body = self.answers[(method, path)]
        text = f"HTTP/1.1 {status} X\nContent-Type: json\n\n{json.dumps(body)}"
        return subprocess.CompletedProcess(argv, 0 if status < 400 else 1, text, "")


def _host(glab):
    return GitLabReviewHost(REPO, runner=glab)


def test_an_approval_given_after_the_head_was_pushed_counts():
    request = _host(Glab()).read("3")
    assert request.state == OPEN and request.approved_head
    assert request.checks == CHECKS_PASSED and request.can_merge is True
    assert (request.source, request.target) == ("lane", "main")


def test_approving_one_commit_and_pushing_another_needs_a_fresh_approval():
    request = _host(Glab(approved_at="2026-11-29T10:00:00Z")).read("3")
    assert not request.approved_head


def test_no_approver_or_an_unmet_rule_is_not_approved():
    assert not _host(Glab(approvers=())).read("3").approved_head
    blocked = _host(Glab(_detail(detailed_merge_status="not_approved"))).read("3")
    assert not blocked.approved_head and blocked.review_required


@pytest.mark.parametrize(
    "changes,check",
    [
        ({"head_pipeline": {"id": 9, "status": "running", "sha": HEAD}}, CHECKS_PENDING),
        ({"head_pipeline": {"id": 9, "status": "success", "sha": "d" * 40}}, CHECKS_PENDING),
        ({"head_pipeline": {"id": 9, "status": "failed", "sha": HEAD}}, CHECKS_FAILED),
        ({"detailed_merge_status": "ci_still_running"}, CHECKS_PENDING),
        ({"head_pipeline": {"id": 9, "status": "success", "sha": "e" * 40,
                            "ref": "refs/merge-requests/3/merge"}}, CHECKS_PASSED),
        ({"head_pipeline": {"id": 9, "status": "manual", "sha": HEAD}}, CHECKS_PENDING),
        ({"head_pipeline": {"id": 9, "status": "canceling", "sha": HEAD}}, CHECKS_FAILED),
    ],
)
def test_the_head_pipeline_gates_the_merge(changes, check):
    assert _host(Glab(_detail(**changes))).read("3").checks == check


def test_maintainer_must_merge_changes_requested_rebase_and_squash():
    assert _host(Glab(_detail(user={"can_merge": False}))).read("3").can_merge is False
    assert _host(Glab(_detail(detailed_merge_status="requested_changes"))).read("3").changes_requested
    assert _host(Glab(_detail(detailed_merge_status="need_rebase"))).read("3").behind
    assert _host(Glab(_detail(squash_on_merge=True))).read("3").squash
    held = _host(Glab(_detail(detailed_merge_status="discussions_not_resolved"))).read("3")
    assert held.blocker == "discussions_not_resolved"


def test_a_project_approval_rule_is_a_review_rule():
    glab = Glab()
    glab.answers[("GET", f"{BASE}/3/approvals")] = (200, {
        "approvals_required": 1, "approved_by": [{"user": {"username": "rev"}}]})
    assert _host(glab).read("3").review_rule
    assert not _host(Glab()).read("3").review_rule


def test_a_refused_merge_says_why_in_gitlab_words():
    glab = Glab(answers={("PUT", f"{BASE}/3/merge"): (
        200, {"state": "opened", "merge_error": "Pipeline must succeed"})})
    assert "Pipeline must succeed" in _host(glab).merge("3", HEAD, squash=False).message


def test_a_squash_merged_request_reports_its_landed_commit():
    merged = _host(Glab(_detail(state="merged", squash_commit_sha=SQUASH))).read("3")
    assert merged.state == MERGED and merged.merge_sha == SQUASH


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (200, {"state": "merged", "squash_commit_sha": SQUASH}, MERGE_DONE),
        (409, {"message": "SHA does not match HEAD of source branch"}, MERGE_HEAD_MOVED),
        (403, {"message": "403 Forbidden"}, MERGE_NOT_ALLOWED),
        (405, {"message": "405 Method Not Allowed"}, MERGE_REFUSED),
    ],
)
def test_the_merge_names_the_submitted_commit_and_never_auto_merges(status, body, expected):
    glab = Glab(answers={("PUT", f"{BASE}/3/merge"): (status, body)})
    answer = _host(glab).merge("3", HEAD, squash=True)
    assert answer.status == expected
    if expected == MERGE_DONE:
        assert answer.merge_sha == SQUASH
    sent = json.loads([call for call in glab.calls if call[0] == "PUT"][0][2])
    assert sent == {"sha": HEAD, "squash": True}


def test_open_posts_the_request_and_reuses_on_conflict():
    glab = Glab(answers={("POST", BASE): (201, {"iid": 3})})
    assert _host(glab).open_request("lane", "main", "t", "b").number == "3"
    sent = json.loads([call for call in glab.calls if call[0] == "POST"][0][2])
    assert sent["source_branch"] == "lane" and sent["target_branch"] == "main"
    refused = Glab(answers={("POST", BASE): (403, {"message": "forbidden"})})
    with pytest.raises(ReviewHostError, match="forbidden"):
        _host(refused).open_request("lane", "main", "t", "b")


def test_an_unreadable_request_refuses_by_name():
    glab = Glab(answers={("GET", f"{BASE}/3"): (404, {"message": "404 Not found"})})
    with pytest.raises(ReviewHostError) as refused:
        _host(glab).read("3")
    assert refused.value.reason == "review_request_unreadable"


def test_comments_count_the_user_notes_the_watch_compares():
    assert _host(Glab(_detail(user_notes_count=4))).read("3").comments == 4
    assert _host(Glab()).read("3").comments == 0
