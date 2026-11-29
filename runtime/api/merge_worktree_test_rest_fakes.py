"""REST fake-response builders for merge-worktree tests.

The review-route tests in :mod:`runtime.api.test_merge_worktree_failfast`
and the engine mechanics tests invoke the merge engine as a subprocess.
Under the REST fake seam the review host is the Yoke GitHub App, whose
GraphQL reads and REST writes go through
:mod:`yoke_core.domain.gh_rest_transport`. This module produces the canned
JSON response files that satisfy each review scenario: GitHub's answers
follow the branch head origin really holds, and a merge really lands on
the bare origin.

Each ``write_*`` function lays down the per-endpoint JSON file the
transport's fake-dir loader reads. Tests choose which set of fakes the
engine sees by ``write_<scenario>(fake_dir, …)``.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Mapping, Optional

from yoke_core.domain.gh_rest_transport import RestRequest
from yoke_core.domain.gh_rest_transport_fakes import fake_response_filename


# Tests always exercise ``owner/repo`` with this name; the project's
# `projects.github_repo` is seeded to match.
TEST_REPO = "anthropics/yoke"
TEST_OWNER, TEST_NAME = TEST_REPO.split("/", 1)

# Stamp on the verdict ``merge_worktree_test_db`` seeds.
DEFAULT_HEAD_SHA = "abc123def"

# Review states the GraphQL fake can project for the pull request.
APPROVED = "approved"
UNAPPROVED = "unapproved"
CHANGES_REQUESTED = "changes_requested"


def _write(
    fake_dir: Path,
    filename: str,
    *,
    status: int = 200,
    body: Any = "",
    headers: Optional[Mapping[str, str]] = None,
    side_effect: Optional[str] = None,
) -> None:
    fake_dir.mkdir(parents=True, exist_ok=True)
    payload: dict = {
        "status": status,
        "headers": dict(headers or {}),
        "body": body,
    }
    if side_effect:
        payload["side_effect"] = side_effect
    (fake_dir / filename).write_text(json.dumps(payload))


def _merge_side_effect_command(origin_path: str, branch: str) -> str:
    """POSIX sh snippet that simulates GitHub's merge by pushing the branch's
    commits into ``origin/main``. Mirrors what the legacy ``MOCK_GH`` ``pr
    merge`` script did. Paths are quoted in ``/`` form so Git for Windows sh
    reads native Windows paths unchanged."""
    origin = Path(origin_path).as_posix()
    work = shlex.quote(f"{origin}.merge-work")
    return (
        "set -e; "
        f"_tmp={work}; "
        'rm -rf "$_tmp"; '
        f'git clone {shlex.quote(origin)} "$_tmp" >/dev/null 2>&1; '
        'cd "$_tmp"; '
        'git config user.email "test@test.com"; '
        'git config user.name "Test"; '
        f'git merge "origin/{branch}" -m "Merge {branch}" >/dev/null 2>&1 || true; '
        "git push origin main >/dev/null 2>&1 || true; "
        'cd /; '
        'rm -rf "$_tmp"'
    )



_STATE_SCRIPT = r"""
import json, subprocess, sys
graphql, origin, branch, number, state, review = sys.argv[1:7]
def sha(ref):
    return subprocess.run(["git", "-C", origin, "rev-parse", ref], capture_output=True,
                          text=True, check=True).stdout.strip()
head = sha("refs/heads/" + branch)
reviews = [] if review == "unapproved" else [{
    "state": "APPROVED" if review == "approved" else "CHANGES_REQUESTED",
    "author": {"login": "reviewer"}, "commit": {"oid": head}}]
check = {"__typename": "CheckRun", "name": "check", "status": "COMPLETED",
         "conclusion": "SUCCESS", "isRequired": True}
pull = {"number": int(number), "url": "https://github.com/anthropics/yoke/pull/" + number,
        "state": state.upper(), "isDraft": False, "headRefName": branch,
        "headRefOid": head, "baseRefName": "main", "mergeStateStatus": "CLEAN",
        "reviewDecision": {"approved": "APPROVED", "unapproved": "REVIEW_REQUIRED",
                           "changes_requested": "CHANGES_REQUESTED"}[review],
        "mergeCommit": {"oid": sha("refs/heads/main")} if state == "merged" else None,
        "latestOpinionatedReviews": {"nodes": reviews},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {
            "contexts": {"nodes": [check]}}}}]}}
nodes = [{"number": int(number)}] if state == "open" else []
body = {"data": {"repository": {"mergeCommitAllowed": True, "squashMergeAllowed": True,
        "rebaseMergeAllowed": True, "pullRequests": {"nodes": nodes}, "pullRequest": pull}}}
with open(graphql, "w") as handle:
    json.dump({"status": 200, "headers": {}, "body": body}, handle)
"""


def graphql_filename() -> str:
    return fake_response_filename(RestRequest(method="POST", path="/graphql"))


def _project_state(
    fake_dir: Path, *, origin_path: str, branch: str, pr_num: str, state: str, review: str
) -> str:
    """POSIX sh running the state script: GitHub's view after this request."""
    import sys

    script = Path(fake_dir) / "review_state.py"
    script.write_text(_STATE_SCRIPT)
    return " ".join(shlex.quote(part) for part in (
        Path(sys.executable).as_posix(), script.as_posix(),
        (Path(fake_dir) / graphql_filename()).as_posix(),
        Path(origin_path).as_posix(), branch, pr_num, state, review,
    ))


def pulls_create_filename() -> str:
    return fake_response_filename(
        RestRequest(method="POST", path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls")
    )


def pulls_merge_filename(pr_num: str) -> str:
    return fake_response_filename(
        RestRequest(
            method="PUT",
            path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls/{pr_num}/merge",
        )
    )


def write_happy_path(
    fake_dir: Path,
    *,
    branch: str,
    origin_path: str,
    pr_num: str = "9999",
    review: str = APPROVED,
    merge_status: int = 200,
) -> None:
    """No open PR yet; creating one projects it with ``review``; merge lands.

    The created PR's head is the branch head origin holds. A 200 merge
    pushes the branch into ``origin/main`` and projects the PR merged with
    that merge commit, so the engine's fresh-fetch proof finds it.
    """
    fake_dir = Path(fake_dir)
    _write(fake_dir, graphql_filename(), body={
        "data": {"repository": {"pullRequests": {"nodes": []}}}
    })
    _write(
        fake_dir, pulls_create_filename(), status=201,
        body={"number": int(pr_num), "html_url": f"https://github.com/{TEST_REPO}/pull/{pr_num}"},
        side_effect=_project_state(
            fake_dir, origin_path=origin_path, branch=branch, pr_num=pr_num,
            state="open", review=review,
        ),
    )
    merged = merge_status == 200
    _write(
        fake_dir, pulls_merge_filename(pr_num), status=merge_status,
        body={"merged": merged, "message": "merged" if merged else "Pull Request is not mergeable"},
        side_effect=merged_side_effect(
            fake_dir, origin_path=origin_path, branch=branch, pr_num=pr_num, review=review
        ) if merged else None,
    )


def merged_side_effect(
    fake_dir: Path, *, origin_path: str, branch: str, pr_num: str = "9999",
    review: str = APPROVED,
) -> str:
    """GitHub merging the PR: the branch lands on main and the PR reads merged."""
    return _merge_side_effect_command(origin_path, branch) + "; " + _project_state(
        fake_dir, origin_path=origin_path, branch=branch, pr_num=pr_num,
        state="merged", review=review,
    )


def write_open_request(
    fake_dir: Path, *, branch: str, origin_path: str, pr_num: str = "42",
    review: str = APPROVED,
) -> None:
    """A PR is already open for ``branch``, which the test pushed to origin."""
    import subprocess

    write_happy_path(
        fake_dir, branch=branch, origin_path=origin_path, pr_num=pr_num, review=review
    )
    (Path(fake_dir) / pulls_create_filename()).unlink()
    command = _project_state(
        fake_dir, origin_path=origin_path, branch=branch, pr_num=pr_num,
        state="open", review=review,
    )
    subprocess.run(shlex.split(command), check=True)


def write_pr_create_hard_fail(fake_dir: Path) -> None:
    """POST /pulls returns 422 with a non-already-exists error."""
    _write(Path(fake_dir), graphql_filename(), body={
        "data": {"repository": {"pullRequests": {"nodes": []}}}
    })
    _write(
        Path(fake_dir), pulls_create_filename(), status=422,
        body={"message": "Validation Failed", "errors": []},
    )
