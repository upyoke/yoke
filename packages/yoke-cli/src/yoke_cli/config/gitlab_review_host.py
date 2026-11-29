"""GitLab merge requests as a review host, through the developer's ``glab``.

Finding the open request reuses the merge-request reader
(:mod:`yoke_cli.config.gitlab_merge_request_read`). Everything else is
``glab api`` with ``--include`` so each answer carries its HTTP status; the
merge is ``PUT …/merge`` with ``sha`` (GitLab refuses it with 409 when the
head moved) and never sets auto-merge.

GitLab ties approvals to the request, not to a commit. An approval counts
for the head only when it was given after GitLab recorded that head as the
request's latest version, so approving one commit and pushing another
waits for a fresh approval whatever the project's reset setting.
"""

from __future__ import annotations

import urllib.parse
from typing import Any, Optional

from yoke_cli.config import provider_cli_api as cli_api
from yoke_cli.config.gitlab_merge_request_read import read_merge_request
from yoke_cli.config.gitlab_repository_selection import (
    GitLabMergeRequestError,
    GitLabRepository,
)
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
    PROVIDER_GLAB,
    MergeAnswer,
    ReviewHostError,
    ReviewRequest,
)
from yoke_contracts.timestamps import InvalidInstant, parse_instant

_PIPELINE_PENDING = frozenset({
    "created", "waiting_for_resource", "preparing", "pending", "running", "scheduled",
    "manual",
})
_PIPELINE_FAILED = frozenset({"failed", "canceled", "canceling"})
_WAITING_STATUSES = frozenset({"checking", "unchecked", "mergeable", "approvals_syncing"})
_APPROVED_NOTE = "approved this merge request"


def _instant(value: Any):
    try:
        return parse_instant(value) if value else None
    except InvalidInstant:
        return None


class GitLabReviewHost:
    """Merge requests on one GitLab project."""

    provider = PROVIDER_GLAB

    def __init__(self, repository: GitLabRepository, *, runner=None) -> None:
        self.repository = repository
        self.runner = runner

    def _call(self, method: str, path: str, body: Optional[dict] = None) -> tuple[int, Any]:
        kwargs = {"runner": self.runner} if self.runner is not None else {}
        return cli_api.call("glab", self.repository.host, method, path, body, **kwargs)

    def _base(self, iid: str = "") -> str:
        base = f"projects/{self.repository.api_project}/merge_requests"
        return f"{base}/{iid}" if iid else base

    def _get(self, path: str) -> Any:
        status, answer = self._call("GET", path)
        if status != 200:
            raise ReviewHostError(
                "review_request_unreadable",
                f"GitLab answered {path} on {self.repository.host}/{self.repository.path} "
                f"with HTTP {status}: {answer}. Check the account can open the "
                "project, then rerun the merge.",
            )
        return answer

    def find_open(self, source: str, target: str) -> Optional[ReviewRequest]:
        kwargs = {"runner": self.runner} if self.runner is not None else {}
        try:
            found = read_merge_request(
                self.repository, source_branch=source, target_branch=target, **kwargs
            )
        except GitLabMergeRequestError as exc:
            if exc.reason == "merge_request_not_found":
                return None
            raise ReviewHostError(exc.reason, str(exc)) from exc
        return self.read(str(found.iid))

    def open_request(self, source: str, target: str, title: str, body: str) -> ReviewRequest:
        status, answer = self._call(
            "POST",
            self._base(),
            {"source_branch": source, "target_branch": target,
             "title": title, "description": body},
        )
        if status in (200, 201) and isinstance(answer, dict) and answer.get("iid"):
            return self.read(str(answer["iid"]))
        if status == 409:
            found = self.find_open(source, target)
            if found is not None:
                return found
        raise ReviewHostError(
            "review_request_open_failed",
            f"GitLab refused to open a merge request from {source} into {target} on "
            f"{self.repository.host}/{self.repository.path} (HTTP {status}): {answer}. "
            "Fix the cause it names, then rerun the merge.",
        )

    def _approved_head(self, iid: str, head: str, approvers: list[Any]) -> bool:
        if not approvers:
            return False
        versions = self._get(f"{self._base(iid)}/versions")
        submitted = [
            _instant(version.get("created_at"))
            for version in versions if isinstance(version, dict)
            and version.get("head_commit_sha") == head
        ]
        since = min((when for when in submitted if when is not None), default=None)
        if since is None:
            return False
        names = {
            str((entry.get("user") or {}).get("username") or "")
            for entry in approvers if isinstance(entry, dict)
        }
        notes = self._get(
            f"{self._base(iid)}/notes?"
            + urllib.parse.urlencode({"sort": "desc", "order_by": "created_at", "per_page": "100"})
        )
        for note in notes if isinstance(notes, list) else []:
            if not isinstance(note, dict) or not note.get("system"):
                continue
            if _APPROVED_NOTE not in str(note.get("body") or ""):
                continue
            author = str((note.get("author") or {}).get("username") or "")
            when = _instant(note.get("created_at"))
            if author in names and when is not None and when >= since:
                return True
        return False

    def read(self, number: str) -> ReviewRequest:
        detail = self._get(self._base(number))
        if not isinstance(detail, dict) or not detail.get("iid"):
            raise ReviewHostError(
                "review_request_unreadable",
                f"GitLab returned no merge request !{number}; update glab "
                "(`glab version`) and rerun the merge.",
            )
        head = str(detail.get("sha") or "")
        approvals = self._get(f"{self._base(number)}/approvals")
        approvers = list((approvals or {}).get("approved_by") or [])
        status = str(detail.get("detailed_merge_status") or "")
        pipeline = detail.get("head_pipeline") or {}
        checks, failed = CHECKS_NONE, ()
        if isinstance(pipeline, dict) and pipeline:
            ran = str(pipeline.get("status") or "")
            # A merged-results pipeline runs on GitLab's own merge commit.
            merged_result = pipeline.get("ref") == f"refs/merge-requests/{detail['iid']}/merge"
            if (pipeline.get("sha") != head and not merged_result) or ran in _PIPELINE_PENDING:
                checks = CHECKS_PENDING
            elif ran in _PIPELINE_FAILED:
                checks, failed = CHECKS_FAILED, (f"pipeline {pipeline.get('id')}={ran}",)
            else:
                checks = CHECKS_PASSED
        if status == "ci_still_running" and checks != CHECKS_FAILED:
            checks = CHECKS_PENDING
        state = {"opened": OPEN, "merged": MERGED}.get(str(detail.get("state") or ""), CLOSED)
        approved = state == OPEN and status != "not_approved" and self._approved_head(
            number, head, approvers
        )
        squash = bool(detail.get("squash_on_merge", detail.get("squash")))
        return ReviewRequest(
            provider=self.provider,
            number=str(detail["iid"]),
            url=str(detail.get("web_url") or ""),
            source=str(detail.get("source_branch") or ""),
            target=str(detail.get("target_branch") or ""),
            head_sha=head,
            state=state,
            draft=bool(detail.get("draft") or detail.get("work_in_progress")),
            approved_head=approved,
            review_required=status == "not_approved",
            review_rule=status == "not_approved"
            or int((approvals or {}).get("approvals_required") or 0) > 0,
            changes_requested=("a reviewer",) if status == "requested_changes" else (),
            checks=checks,
            failed_checks=failed,
            can_merge=(detail.get("user") or {}).get("can_merge"),
            behind=status == "need_rebase",
            conflicted=bool(detail.get("has_conflicts")) or status == "conflict",
            blocker="" if status in _WAITING_STATUSES else status,
            merge_sha=str(
                detail.get("merge_commit_sha") or detail.get("squash_commit_sha")
                or (head if state == MERGED else "")
            ),
            squash=squash,
            comments=int(detail.get("user_notes_count") or 0),
        )

    def merge(self, number: str, head_sha: str, *, squash: bool) -> MergeAnswer:
        status, answer = self._call(
            "PUT", f"{self._base(number)}/merge", {"sha": head_sha, "squash": squash}
        )
        said = answer if isinstance(answer, dict) else {}
        message = str(said.get("merge_error") or said.get("message") or answer or "")
        if status == 200 and isinstance(answer, dict) and answer.get("state") == "merged":
            return MergeAnswer(
                MERGE_DONE, "",
                str(answer.get("merge_commit_sha") or answer.get("squash_commit_sha") or ""),
            )
        if status == 409:
            return MergeAnswer(MERGE_HEAD_MOVED, message)
        if status == 403:
            return MergeAnswer(MERGE_NOT_ALLOWED, message or f"HTTP {status}")
        # 405 is GitLab's word for not mergeable yet (approvals, draft, threads).
        return MergeAnswer(MERGE_REFUSED, f"HTTP {status}: {message}")


__all__ = ["GitLabReviewHost"]
