"""REST fake-response builders for merge-worktree tests.

The failfast / orchestration tests in
:mod:`runtime.api.test_merge_worktree_failfast` invoke the merge engine
as a subprocess. The engine no longer shells out to ``gh``; it issues REST calls through
:mod:`yoke_core.domain.gh_rest_transport`. This module produces the
canned JSON response files that satisfy each merge scenario, mirroring
the role the ``MOCK_GH_*`` shell-script constants used to play.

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

# Stamp on the verdict ``merge_worktree_test_db`` seeds. It names no pushed
# commit, so a merge that reaches the no-CI local substitute refuses it as
# stale; a test exercising that path restamps the verdict with its lane head.
DEFAULT_HEAD_SHA = "abc123def"

# GitHub reports the commit the engine pushed as the PR head; these fakes do
# the same by reading the branch from origin when the PR is created or found.
CHECKS_PASSING = "passing"
CHECKS_NONE = "none"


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


def _head_projection_side_effect(
    fake_dir: Path, *, origin_path: str, branch: str, pr_num: str, checks: str,
) -> str:
    """POSIX sh snippet that writes ``pulls/{n}`` and its check-runs for the
    branch head origin now holds, as GitHub would after the push."""
    pulls_get = {
        "status": 200, "headers": {},
        "body": {
            "number": int(pr_num), "head": {"sha": "HEADSHAPLACEHOLDER"},
            "mergeable_state": "clean", "mergeable": True,
        },
    }
    runs = (
        [{"status": "completed", "conclusion": "success"}]
        if checks == CHECKS_PASSING else []
    )
    check_runs = {"status": 200, "headers": {}, "body": {"check_runs": runs}}
    fake = Path(fake_dir).as_posix()
    get_path = shlex.quote(f"{fake}/{pulls_get_filename(pr_num)}")
    runs_path = '"' + f"{fake}/{check_runs_filename('HEADSHAPLACEHOLDER')}".replace(
        "HEADSHAPLACEHOLDER", "${sha}"
    ) + '"'
    origin = shlex.quote(Path(origin_path).as_posix())
    return (
        "set -e; "
        f"sha=$(git -C {origin} rev-parse refs/heads/{shlex.quote(branch)}); "
        f"printf '%s' {shlex.quote(json.dumps(pulls_get))} "
        f"| sed \"s/HEADSHAPLACEHOLDER/$sha/\" > {get_path}; "
        f"printf '%s' {shlex.quote(json.dumps(check_runs))} > {runs_path}"
    )


def pulls_create_filename() -> str:
    return fake_response_filename(
        RestRequest(method="POST", path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls")
    )


def pulls_list_filename(branch: str) -> str:
    return fake_response_filename(
        RestRequest(
            method="GET",
            path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls",
            query={"head": f"{TEST_OWNER}:{branch}", "state": "open"},
        )
    )


def pulls_get_filename(pr_num: str) -> str:
    return fake_response_filename(
        RestRequest(
            method="GET",
            path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls/{pr_num}",
        )
    )


def pulls_merge_filename(pr_num: str) -> str:
    return fake_response_filename(
        RestRequest(
            method="PUT",
            path=f"/repos/{TEST_OWNER}/{TEST_NAME}/pulls/{pr_num}/merge",
        )
    )


def check_runs_filename(sha: str) -> str:
    return fake_response_filename(
        RestRequest(
            method="GET",
            path=f"/repos/{TEST_OWNER}/{TEST_NAME}/commits/{sha}/check-runs",
        )
    )


# ---------------------------------------------------------------------------
# Scenario writers
# ---------------------------------------------------------------------------


def write_happy_path(
    fake_dir: Path,
    *,
    branch: str,
    origin_path: str,
    pr_num: str = "9999",
    checks: str = CHECKS_PASSING,
    merges: bool = True,
) -> None:
    """Successful PR create, checks on the pushed head, then merge.

    Creating the PR projects ``pulls/{n}`` and its check-runs from the branch
    head origin holds. With ``merges`` the merge fake pushes the branch into
    ``origin/main`` so the engine's ancestry verification finds the merge.
    """
    fake_dir = Path(fake_dir)
    _write(
        fake_dir,
        pulls_create_filename(),
        status=201,
        body={
            "number": int(pr_num),
            "html_url": f"https://github.com/{TEST_REPO}/pull/{pr_num}",
        },
        side_effect=_head_projection_side_effect(
            fake_dir, origin_path=origin_path, branch=branch,
            pr_num=pr_num, checks=checks,
        ),
    )
    _write(
        fake_dir,
        pulls_merge_filename(pr_num),
        body={"merged": True, "message": "Pull Request successfully merged"},
        side_effect=(
            _merge_side_effect_command(origin_path, branch) if merges else None
        ),
    )


def write_pr_create_hard_fail(fake_dir: Path) -> None:
    """POST /pulls returns 422 with a non-already-exists error."""
    fake_dir = Path(fake_dir)
    _write(
        fake_dir,
        pulls_create_filename(),
        status=422,
        body={"message": "Validation Failed", "errors": []},
    )
    # pr_list is never reached, but writing for safety.


def write_pr_create_empty_url(fake_dir: Path) -> None:
    """POST /pulls returns 201 with no number/url (degenerate)."""
    fake_dir = Path(fake_dir)
    _write(
        fake_dir,
        pulls_create_filename(),
        status=201,
        body={},  # no number, no html_url
    )


def write_pr_exists_reuse(
    fake_dir: Path,
    *,
    branch: str,
    origin_path: str,
    pr_num: str = "42",
) -> None:
    """POST /pulls returns 422 already-exists; GET /pulls?head=… returns a PR."""
    fake_dir = Path(fake_dir)
    _write(
        fake_dir,
        pulls_create_filename(),
        status=422,
        body={
            "message": (
                f"A pull request already exists for {TEST_OWNER}:{branch}"
            ),
            "errors": [
                {
                    "resource": "PullRequest",
                    "code": "custom",
                    "message": (
                        f"A pull request already exists for {TEST_OWNER}:{branch}"
                    ),
                }
            ],
        },
    )
    _write(
        fake_dir,
        pulls_list_filename(branch),
        body=[
            {
                "number": int(pr_num),
                "html_url": f"https://github.com/{TEST_REPO}/pull/{pr_num}",
            }
        ],
        side_effect=_head_projection_side_effect(
            fake_dir, origin_path=origin_path, branch=branch,
            pr_num=pr_num, checks=CHECKS_PASSING,
        ),
    )
    _write(
        fake_dir,
        pulls_merge_filename(pr_num),
        body={"merged": True, "message": "Pull Request successfully merged"},
        side_effect=_merge_side_effect_command(origin_path, branch),
    )


def write_pr_exists_unresolvable(fake_dir: Path, *, branch: str) -> None:
    """POST /pulls returns 422 already-exists; GET /pulls returns empty."""
    fake_dir = Path(fake_dir)
    _write(
        fake_dir,
        pulls_create_filename(),
        status=422,
        body={
            "message": (
                f"A pull request already exists for {TEST_OWNER}:{branch}"
            )
        },
    )
    _write(fake_dir, pulls_list_filename(branch), body=[])


def write_pr_merge_fail(
    fake_dir: Path, *, branch: str, origin_path: str, pr_num: str = "9999",
) -> None:
    """Happy path through PR create + CI, then PUT /merge returns 409."""
    write_happy_path(
        fake_dir, branch=branch, origin_path=origin_path, pr_num=pr_num,
        merges=False,
    )
    _write(
        Path(fake_dir),
        pulls_merge_filename(pr_num),
        status=409,
        body={"message": "Pull Request is not mergeable"},
    )
