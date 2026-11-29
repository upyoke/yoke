"""The review route end to end through the merge engine and the REST seam.

The engine publishes only the lane branch, opens or reuses its pull
request, and merges only once the submitted commit is approved and green,
naming that commit; anything else waits with exit 9 or refuses, and
nothing lands. Each test seeds:

- a ``yoke`` project with ``github_repo='anthropics/yoke'``
- a verified GitHub App installation and project repo binding
- ``items.project_id`` pointing at Yoke so the engine's auth precondition resolves
- ``YOKE_REST_FAKE_DIR`` pointing at per-test canned response files
  produced by :mod:`runtime.api.merge_worktree_test_rest_fakes`

The mock-``gh`` PATH script is still installed for the residual
operations the engine performs against the origin repo (the post-merge
``do_local_merge`` style cleanup), but every PR-related REST call is
satisfied by the fake-dir files.
"""

# The shared pytest fixture intentionally shares its name with test parameters.
# ruff: noqa: F811

from __future__ import annotations

import pytest

from yoke_contracts.hook_runner.repo_paths import normalize_repo_path

from runtime.api import merge_worktree_test_rest_fakes as rest_fakes
from runtime.api.merge_worktree_full_test_support import (
    MergeEnv,
    _git,
    _listed_worktrees,
    _write_file,
    merge_env as merge_env,
    run_merge,
)


@pytest.fixture
def rest_env(merge_env: MergeEnv):
    """Wrap ``merge_env`` and clear the shared fake-dir for per-test overrides.

    The shared ``merge_env`` fixture already seeds the ``yoke`` project,
    GitHub App installation and repo binding, binds the synthetic item row to
    ``project='yoke'``, and pre-populates the
    fake-dir with happy-path REST responses. Failfast tests need
    scenario-specific responses, so this fixture clears the fake-dir to
    a clean slate before each test.
    """
    fake_dir = merge_env.rest_fake_dir
    for f in fake_dir.iterdir() if fake_dir.exists() else []:
        f.unlink()
    fake_dir.mkdir(parents=True, exist_ok=True)
    return merge_env, fake_dir


def _run(rest_env, *, extra_env=None):
    env, _fake_dir = rest_env
    return run_merge(env, extra_env=extra_env)


def _branch():
    from runtime.api.merge_worktree_full_test_support import TEST_BRANCH

    return TEST_BRANCH


class TestReviewLanding:
    """Submit, wait, merge pinned, and prove the landing on a fresh fetch."""

    def test_approved_request_merges_and_is_proven(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(fake_dir, branch=_branch(), origin_path=str(env.origin))
        result = _run(rest_env)
        assert result.exit_code == 0, result.stdout + result.stderr
        out = result.stdout
        assert "Review request: https://github.com/anthropics/yoke/pull/9999" in out
        assert out.find("YOKE_REVIEW_LANDED=") < out.find("Successfully merged")
        landed = out.split("YOKE_REVIEW_LANDED=", 1)[1].split()[0]
        origin_main = _git(env.repo, "rev-parse", "origin/main").stdout.strip()
        assert landed == origin_main

    def test_unapproved_request_waits_and_lands_nothing(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin),
            review=rest_fakes.UNAPPROVED,
        )
        before = _git(env.origin, "rev-parse", "main").stdout.strip()
        result = _run(rest_env)
        assert result.exit_code == 9, result.stdout + result.stderr
        assert "review_waiting:" in result.stdout
        assert "YOKE_REVIEW_REQUEST=yoke-app 9999 " in result.stdout
        assert _git(env.origin, "rev-parse", "main").stdout.strip() == before
        assert normalize_repo_path(str(env.worktree)) in _listed_worktrees(env.repo)

    def test_requested_changes_wait_for_a_new_commit(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin),
            review=rest_fakes.CHANGES_REQUESTED,
        )
        result = _run(rest_env)
        assert result.exit_code == 9
        assert "review_changes_requested: reviewer requested changes" in result.stdout

    def test_head_moved_refusal_names_the_approved_commit(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin), merge_status=409,
        )
        before = _git(env.origin, "rev-parse", "main").stdout.strip()
        result = _run(rest_env)
        assert result.exit_code == 1
        assert "review_head_moved: the host refused merging" in result.stdout
        assert "Successfully merged" not in result.stdout
        assert _git(env.origin, "rev-parse", "main").stdout.strip() == before

    def test_merge_not_allowed_waits_for_a_maintainer(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin), merge_status=403,
        )
        result = _run(rest_env)
        assert result.exit_code == 9
        assert "review_maintainer_must_merge:" in result.stdout

    def test_a_request_the_host_will_not_merge_yet_refuses_in_its_words(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin), merge_status=405,
        )
        before = _git(env.origin, "rev-parse", "main").stdout.strip()
        result = _run(rest_env)
        assert result.exit_code == 1
        assert "review_merge_refused:" in result.stdout
        assert "review_maintainer_must_merge" not in result.stdout
        assert _git(env.origin, "rev-parse", "main").stdout.strip() == before

    def test_open_request_is_reused_not_reopened(self, rest_env) -> None:
        env, fake_dir = rest_env
        _git(env.worktree, "push", "origin", f"HEAD:refs/heads/{_branch()}")
        rest_fakes.write_open_request(
            fake_dir, branch=_branch(), origin_path=str(env.origin), pr_num="42"
        )
        result = _run(rest_env)
        assert result.exit_code == 0, result.stdout + result.stderr
        assert "pull/42" in result.stdout
        assert not (fake_dir / rest_fakes.pulls_create_filename()).exists()

    def test_open_refusal_lands_nothing(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_pr_create_hard_fail(fake_dir)
        before = _git(env.origin, "rev-parse", "main").stdout.strip()
        result = _run(rest_env)
        assert result.exit_code == 1
        assert "review_request_open_failed:" in result.stdout
        assert _git(env.origin, "rev-parse", "main").stdout.strip() == before

    def test_local_target_ahead_is_never_pushed(self, rest_env) -> None:
        env, fake_dir = rest_env
        rest_fakes.write_happy_path(
            fake_dir, branch=_branch(), origin_path=str(env.origin),
            review=rest_fakes.UNAPPROVED,
        )
        _write_file(env.repo / "main-only.txt", "local only\n")
        _git(env.repo, "add", "main-only.txt")
        _git(env.repo, "commit", "-m", "local main ahead of origin")
        result = _run(rest_env)
        assert result.exit_code == 9
        log = _git(env.origin, "log", "main", "--oneline").stdout
        assert "local main ahead of origin" not in log
