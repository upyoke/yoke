"""GitHub pull requests as a review host, over the App or the developer's gh."""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_cli.config import provider_cli_api as cli_api
from yoke_contracts.github_review_host import FIND_QUERY, GitHubReviewHost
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
OLD = "b" * 40


def _pull(**changes):
    pull = {
        "number": 7, "url": "https://github.com/o/r/pull/7", "state": "OPEN",
        "isDraft": False, "headRefName": "lane", "headRefOid": HEAD, "baseRefName": "main",
        "mergeStateStatus": "CLEAN", "reviewDecision": "APPROVED", "mergeCommit": None,
        "latestOpinionatedReviews": {"nodes": [
            {"state": "APPROVED", "author": {"login": "ana"}, "commit": {"oid": HEAD}},
        ]},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
            {"__typename": "CheckRun", "name": "check", "status": "COMPLETED",
             "conclusion": "SUCCESS", "isRequired": True},
            {"__typename": "CheckRun", "name": "lint", "status": "IN_PROGRESS",
             "isRequired": False},
        ]}}}}]},
    }
    pull.update(changes)
    return pull


class Api:
    def __init__(self, pull=None, *, found=(), rest=None, merge_commit=True):
        self.pull, self.found, self.calls = pull, list(found), []
        self.rest_answers = dict(rest or {})
        self.merge_commit = merge_commit

    def graphql(self, query, variables):
        self.calls.append(("graphql", variables))
        if query == FIND_QUERY:
            nodes = [{"number": number} for number in self.found]
            return {"repository": {"pullRequests": {"nodes": nodes}}}
        return {"repository": {"mergeCommitAllowed": self.merge_commit,
                               "squashMergeAllowed": True, "rebaseMergeAllowed": False,
                               "pullRequest": self.pull}}

    def rest(self, method, path, body=None):
        self.calls.append((method, path, body))
        return self.rest_answers[(method, path)]


def _host(api):
    return GitHubReviewHost(api, "o/r", provider="gh")


def test_an_approval_of_the_head_with_green_required_checks_reads_ready():
    request = _host(Api(_pull())).read("7")
    assert request.state == OPEN and request.approved_head and not request.review_required
    assert request.checks == CHECKS_PASSED  # the optional pending check does not count
    assert (request.source, request.target, request.head_sha) == ("lane", "main", HEAD)


def test_an_approval_of_an_earlier_commit_is_not_an_approval_of_the_head():
    pull = _pull(latestOpinionatedReviews={"nodes": [
        {"state": "APPROVED", "author": {"login": "ana"}, "commit": {"oid": OLD}},
    ]})
    assert not _host(Api(pull)).read("7").approved_head


def test_a_change_request_holds_even_where_the_branch_requires_no_review():
    pull = _pull(reviewDecision=None, latestOpinionatedReviews={"nodes": [
        {"state": "APPROVED", "author": {"login": "ana"}, "commit": {"oid": HEAD}},
        {"state": "CHANGES_REQUESTED", "author": {"login": "bo"}, "commit": {"oid": OLD}},
    ]})
    request = _host(Api(pull)).read("7")
    assert request.changes_requested == ("bo",) and not request.review_rule
    assert _host(Api(_pull())).read("7").review_rule


def test_requested_changes_required_review_and_check_states():
    pull = _pull(reviewDecision="CHANGES_REQUESTED", latestOpinionatedReviews={"nodes": [
        {"state": "CHANGES_REQUESTED", "author": {"login": "bo"}, "commit": {"oid": HEAD}},
    ]})
    assert _host(Api(pull)).read("7").changes_requested == ("bo",)
    assert _host(Api(_pull(reviewDecision="REVIEW_REQUIRED"))).read("7").review_required
    failing = _pull(commits={"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
        {"__typename": "CheckRun", "name": "check", "status": "COMPLETED",
         "conclusion": "FAILURE", "isRequired": True},
        {"__typename": "StatusContext", "context": "ci", "state": "PENDING", "isRequired": True},
    ]}}}}]})
    read = _host(Api(failing)).read("7")
    assert read.checks == CHECKS_FAILED and read.failed_checks == ("check=failure",)
    pending = _pull(commits={"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"nodes": [
        {"__typename": "StatusContext", "context": "ci", "state": "PENDING", "isRequired": True},
    ]}}}}]})
    assert _host(Api(pending)).read("7").checks == CHECKS_PENDING


def test_merged_behind_and_squash_only_repositories():
    merged = _host(Api(_pull(state="MERGED", mergeCommit={"oid": OLD}))).read("7")
    assert merged.state == MERGED and merged.merge_sha == OLD
    assert _host(Api(_pull(mergeStateStatus="BEHIND"))).read("7").behind
    assert _host(Api(_pull(mergeStateStatus="DIRTY"))).read("7").conflicted
    assert _host(Api(_pull(), merge_commit=False)).read("7").squash


def test_find_reuses_the_one_open_request_and_refuses_two():
    assert _host(Api(_pull(), found=[7])).find_open("lane", "main").number == "7"
    assert _host(Api(_pull(), found=[])).find_open("lane", "main") is None
    with pytest.raises(ReviewHostError, match="More than one open pull request"):
        _host(Api(_pull(), found=[7, 8])).find_open("lane", "main")


def test_open_creates_or_reuses_on_already_exists():
    created = Api(_pull(), rest={("POST", "repos/o/r/pulls"): (201, {"number": 7})})
    assert _host(created).open_request("lane", "main", "t", "b").number == "7"
    assert created.calls[0][2]["head"] == "lane" and created.calls[0][2]["base"] == "main"
    exists = Api(_pull(), found=[7], rest={
        ("POST", "repos/o/r/pulls"): (422, {"message": "A pull request already exists for o:lane"}),
    })
    assert _host(exists).open_request("lane", "main", "t", "b").number == "7"
    refused = Api(_pull(), rest={("POST", "repos/o/r/pulls"): (403, {"message": "denied"})})
    with pytest.raises(ReviewHostError, match="review_request_open_failed|denied"):
        _host(refused).open_request("lane", "main", "t", "b")


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (200, {"merged": True, "sha": OLD}, MERGE_DONE),
        (409, {"message": "Head branch was modified"}, MERGE_HEAD_MOVED),
        (405, {"message": "At least 1 approving review is required"}, MERGE_REFUSED),
        (403, {"message": "not permitted"}, MERGE_NOT_ALLOWED),
        (422, {"message": "invalid"}, MERGE_REFUSED),
    ],
)
def test_the_merge_is_pinned_to_the_submitted_commit(status, body, expected):
    api = Api(_pull(), rest={("PUT", "repos/o/r/pulls/7/merge"): (status, body)})
    answer = _host(api).merge("7", HEAD, squash=False)
    assert answer.status == expected
    put = [call for call in api.calls if call[0] == "PUT"][0]
    assert put[2] == {"sha": HEAD, "merge_method": "merge"}


def test_a_squash_only_repository_merges_by_squash():
    api = Api(_pull(), merge_commit=False,
              rest={("PUT", "repos/o/r/pulls/7/merge"): (200, {"merged": True, "sha": OLD})})
    _host(api).merge("7", HEAD, squash=True)
    assert [c for c in api.calls if c[0] == "PUT"][0][2]["merge_method"] == "squash"


def _runner(stdout="", stderr="", code=0, raises=None, seen=None):
    def run(argv, **kwargs):
        if seen is not None:
            seen.append((argv, kwargs))
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(argv, code, stdout, stderr)

    return run


def test_gh_api_returns_every_http_answer_with_its_status():
    seen = []
    included = 'HTTP/2.0 405 Method Not Allowed\nContent-Type: json\n\n{"message": "no"}'
    status, body = cli_api.call(
        "gh", "github.com", "PUT", "repos/o/r/pulls/7/merge", {"sha": HEAD},
        runner=_runner(included, code=1, seen=seen),
    )
    assert (status, body) == (405, {"message": "no"})
    argv, kwargs = seen[0]
    assert argv[:8] == ["gh", "api", "--hostname", "github.com", "--include", "-X", "PUT",
                        "repos/o/r/pulls/7/merge"]
    assert json.loads(kwargs["input"]) == {"sha": HEAD}
    assert argv[8:] == ["--input", "-", "-H", "Content-Type: application/json"]
    assert kwargs["env"]["GH_PROMPT_DISABLED"] == "1" and "GH_HOST" not in kwargs["env"]
    cli_api.call("gh", "github.com", "GET", "repos/o/r", runner=_runner(included, seen=seen))
    assert "input" not in seen[1][1]  # a read does not take the caller's stdin


@pytest.mark.parametrize(
    "runner,reason",
    [
        (_runner(raises=FileNotFoundError("gh")), "review_tool_missing"),
        (_runner(raises=subprocess.TimeoutExpired("gh", 30)), "review_host_timeout"),
        (_runner(stderr="To get started with GitHub CLI, please run:  gh auth login", code=4),
         "review_sign_in_expired"),
        (_runner("HTTP/2.0 401 Unauthorized\n\n{\"message\": \"Bad credentials\"}", code=1),
         "review_sign_in_expired"),
        (_runner(stderr="x509: certificate signed by unknown authority", code=1),
         "review_host_tls_untrusted"),
        (_runner(stderr="dial tcp: lookup failed", code=1), "review_host_unreachable"),
    ],
)
def test_no_answer_is_a_named_refusal(runner, reason):
    with pytest.raises(ReviewHostError) as refused:
        cli_api.call("gh", "github.com", "GET", "repos/o/r", runner=runner)
    assert refused.value.reason == reason
    assert "gh" in str(refused.value)


def test_gh_graphql_errors_refuse():
    api = cli_api.CliGitHubApi("github.com", runner=_runner(
        'HTTP/2.0 200 OK\n\n{"errors": [{"message": "Could not resolve"}]}'
    ))
    with pytest.raises(ReviewHostError, match="review_request_unreadable|Could not resolve"):
        api.graphql("query", {})


def test_comments_count_the_conversation_and_reviews_the_watch_compares():
    request = _host(Api(_pull(comments={"totalCount": 2}, reviews={"totalCount": 3}))).read("7")
    assert request.comments == 5
    assert _host(Api(_pull())).read("7").comments == 0
