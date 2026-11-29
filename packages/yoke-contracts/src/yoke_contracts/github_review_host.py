"""GitHub pull requests as a review host, over any authorized transport.

The Yoke GitHub App and the developer's ``gh`` reach the same GitHub API,
so one host serves both: the caller supplies a :class:`GitHubApi` that
carries its own sign-in, and everything GitHub says is read here once.

One GraphQL document answers a whole read: state, head, target, draft,
review decision, each reviewer's latest review and the commit it covered,
and the required checks on the head commit. Opening and merging are the
REST calls every GitHub client uses; the merge always names the commit it
was approved for (``sha``), so GitHub refuses it if the head moved.
"""

from __future__ import annotations

from typing import Any, Optional, Protocol

from yoke_contracts.review_request import (
    CHECKS_FAILED,
    CHECKS_NONE,
    CHECKS_PASSED,
    CHECKS_PENDING,
    CLOSED,
    MERGED,
    MERGE_DONE,
    MERGE_HEAD_MOVED,
    MERGE_NOT_ALLOWED,
    MERGE_REFUSED,
    OPEN,
    MergeAnswer,
    ReviewHostError,
    ReviewRequest,
)


class GitHubApi(Protocol):
    """A GitHub API reached with one sign-in.

    ``rest`` returns the HTTP status and parsed body for every answer the
    host gave, 4xx included; it raises :class:`ReviewHostError` only when
    there was no answer (unreachable, signed out). ``graphql`` returns the
    ``data`` object or raises.
    """

    def rest(self, method: str, path: str, body: Optional[dict] = None) -> tuple[int, Any]: ...

    def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...


_PULL_FIELDS = """
      number url state isDraft headRefName headRefOid baseRefName
      mergeStateStatus reviewDecision mergeCommit { oid }
      comments { totalCount } reviews { totalCount }
      latestOpinionatedReviews(last: 100, writersOnly: true) {
        nodes { state author { login } commit { oid } } }
      commits(last: 1) { nodes { commit { statusCheckRollup { contexts(last: 100) { nodes {
        __typename
        ... on CheckRun { name status conclusion isRequired(pullRequestNumber: $number) }
        ... on StatusContext { context state isRequired(pullRequestNumber: $number) }
      } } } } } }
"""

READ_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) {\n"
    "  repository(owner: $owner, name: $name) {\n"
    "    mergeCommitAllowed squashMergeAllowed rebaseMergeAllowed\n"
    "    pullRequest(number: $number) {" + _PULL_FIELDS + "    }\n  }\n}\n"
)

FIND_QUERY = """
query($owner: String!, $name: String!, $head: String!, $base: String!) {
  repository(owner: $owner, name: $name) {
    pullRequests(headRefName: $head, baseRefName: $base, states: OPEN, first: 2) {
      nodes { number }
    }
  }
}
"""

_GREEN = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
_STATUS_PENDING = frozenset({"PENDING", "EXPECTED"})


def _checks(pull: dict[str, Any]) -> tuple[str, tuple[str, ...]]:
    nodes = (((pull.get("commits") or {}).get("nodes") or [{}])[-1] or {})
    rollup = ((nodes.get("commit") or {}).get("statusCheckRollup") or {})
    contexts = ((rollup.get("contexts") or {}).get("nodes")) or []
    pending, failed, seen = False, [], False
    for node in contexts:
        if not isinstance(node, dict) or not node.get("isRequired"):
            continue
        seen = True
        if node.get("__typename") == "StatusContext":
            name, state = str(node.get("context") or "status"), str(node.get("state") or "")
            if state in _STATUS_PENDING:
                pending = True
            elif state != "SUCCESS":
                failed.append(f"{name}={state.lower()}")
            continue
        name = str(node.get("name") or "check")
        if str(node.get("status") or "") != "COMPLETED":
            pending = True
        elif str(node.get("conclusion") or "") not in _GREEN:
            failed.append(f"{name}={str(node.get('conclusion') or '').lower()}")
    if failed:
        return CHECKS_FAILED, tuple(failed)
    if pending:
        return CHECKS_PENDING, ()
    return (CHECKS_PASSED if seen else CHECKS_NONE), ()


def parse_pull_request(
    repository: dict[str, Any], *, provider: str
) -> ReviewRequest:
    """The review request a :data:`READ_QUERY` answer describes."""
    pull = repository.get("pullRequest")
    if not isinstance(pull, dict) or not pull.get("number"):
        raise ReviewHostError(
            "review_request_unreadable",
            "GitHub answered with no pull request; check the number and that "
            "the sign-in can read the repository, then retry.",
        )
    head = str(pull.get("headRefOid") or "")
    # Each writer's latest approval or change request: a later comment does
    # not hide an approval, and a reviewer who cannot approve is not counted.
    opinions = (pull.get("latestOpinionatedReviews") or {}).get("nodes") or []
    reviews = [node for node in opinions if isinstance(node, dict)]
    approved = any(
        node.get("state") == "APPROVED"
        and str((node.get("commit") or {}).get("oid") or "") == head
        for node in reviews
    )
    changes = tuple(
        str((node.get("author") or {}).get("login") or "a reviewer")
        for node in reviews
        if node.get("state") == "CHANGES_REQUESTED"
    )
    checks, failed = _checks(pull)
    merge_state = str(pull.get("mergeStateStatus") or "").upper()
    state = {"MERGED": MERGED, "CLOSED": CLOSED}.get(str(pull.get("state") or ""), OPEN)
    squash = not repository.get("mergeCommitAllowed") and bool(
        repository.get("squashMergeAllowed")
    )
    return ReviewRequest(
        provider=provider,
        number=str(pull["number"]),
        url=str(pull.get("url") or ""),
        source=str(pull.get("headRefName") or ""),
        target=str(pull.get("baseRefName") or ""),
        head_sha=head,
        state=state,
        draft=bool(pull.get("isDraft")),
        approved_head=approved,
        review_required=pull.get("reviewDecision") == "REVIEW_REQUIRED",
        # GitHub reports no decision when the branch requires no review.
        review_rule=pull.get("reviewDecision") is not None,
        changes_requested=changes,
        checks=checks,
        failed_checks=failed,
        behind=merge_state == "BEHIND",
        conflicted=merge_state == "DIRTY",
        blocker=merge_state.lower() if merge_state == "BLOCKED" else "",
        merge_sha=str((pull.get("mergeCommit") or {}).get("oid") or ""),
        squash=squash,
        comments=_total(pull.get("comments")) + _total(pull.get("reviews")),
    )


def _total(connection: Any) -> int:
    if not isinstance(connection, dict):
        return 0
    try:
        return max(0, int(connection.get("totalCount") or 0))
    except (TypeError, ValueError):
        return 0


def merge_method(repository: dict[str, Any]) -> str:
    """The method the repository allows, preferring a merge commit."""
    for key, method in (
        ("mergeCommitAllowed", "merge"),
        ("squashMergeAllowed", "squash"),
        ("rebaseMergeAllowed", "rebase"),
    ):
        if repository.get(key):
            return method
    return "merge"


def _message(body: Any) -> str:
    return str((body or {}).get("message") or "") if isinstance(body, dict) else str(body or "")


class GitHubReviewHost:
    """Pull requests on one GitHub repository (``owner/name``)."""

    def __init__(self, api: GitHubApi, repository: str, *, provider: str) -> None:
        self.api = api
        self.repository = repository
        self.provider = provider
        self.owner, _, self.name = repository.partition("/")

    def _repository(self, number: str) -> dict[str, Any]:
        data = self.api.graphql(
            READ_QUERY, {"owner": self.owner, "name": self.name, "number": int(number)}
        )
        repository = (data or {}).get("repository")
        if not isinstance(repository, dict):
            raise ReviewHostError(
                "review_repository_unreadable",
                f"GitHub returned no repository {self.repository} to this sign-in; "
                "check the remote and that the sign-in can read it, then retry.",
            )
        return repository

    def read(self, number: str) -> ReviewRequest:
        return parse_pull_request(self._repository(number), provider=self.provider)

    def find_open(self, source: str, target: str) -> Optional[ReviewRequest]:
        data = self.api.graphql(
            FIND_QUERY,
            {"owner": self.owner, "name": self.name, "head": source, "base": target},
        )
        nodes = ((((data or {}).get("repository") or {}).get("pullRequests") or {})
                 .get("nodes")) or []
        if len(nodes) > 1:
            raise ReviewHostError(
                "review_request_ambiguous",
                f"More than one open pull request on {self.repository} from {source} "
                f"into {target}; close the extra ones and retry.",
            )
        return self.read(str(nodes[0]["number"])) if nodes else None

    def open_request(self, source: str, target: str, title: str, body: str) -> ReviewRequest:
        status, answer = self.api.rest(
            "POST",
            f"repos/{self.repository}/pulls",
            {"title": title, "head": source, "base": target, "body": body},
        )
        if status in (200, 201) and isinstance(answer, dict) and answer.get("number"):
            return self.read(str(answer["number"]))
        if status == 422 and "already exists" in str(answer).lower():
            found = self.find_open(source, target)
            if found is not None:
                return found
        raise ReviewHostError(
            "review_request_open_failed",
            f"GitHub refused to open a pull request from {source} into {target} on "
            f"{self.repository} (HTTP {status}): {_message(answer) or answer}. "
            "Fix the cause it names, then rerun the merge.",
        )

    def merge(self, number: str, head_sha: str, *, squash: bool) -> MergeAnswer:
        method = "squash" if squash else merge_method(self._repository(number))
        status, answer = self.api.rest(
            "PUT",
            f"repos/{self.repository}/pulls/{number}/merge",
            {"sha": head_sha, "merge_method": method},
        )
        message = _message(answer)
        if status == 200 and isinstance(answer, dict) and answer.get("merged"):
            return MergeAnswer(MERGE_DONE, message, str(answer.get("sha") or ""))
        if status == 409:
            return MergeAnswer(MERGE_HEAD_MOVED, message)
        if status == 403:
            return MergeAnswer(MERGE_NOT_ALLOWED, message or f"HTTP {status}")
        # 405 is GitHub saying the request is not mergeable yet, in its own words.
        return MergeAnswer(MERGE_REFUSED, f"HTTP {status}: {message or answer}")


__all__ = [
    "FIND_QUERY",
    "GitHubApi",
    "GitHubReviewHost",
    "READ_QUERY",
    "merge_method",
    "parse_pull_request",
]
