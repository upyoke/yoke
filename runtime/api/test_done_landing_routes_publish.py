"""Every route Done lands through publishes its own merge to origin.

Done's closeout pushes nothing, so each landing route has to leave origin's
base branch holding the lane's work by the time it reports success. These
run the real merge engine against a bare origin and a stubbed host.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

from runtime.api.merge_worktree_full_test_support import (
    TEST_BRANCH,
    MergeEnv,
    _create_epic_tasks_db,
    _git,
    _insert_canonical_integration_simulation,
    merge_env as _shared_merge_env,
    run_merge,
)


@pytest.fixture
def merge_env(tmp_path, request):
    return _shared_merge_env.__wrapped__(tmp_path, request)


def _lane_head_and_files(env: MergeEnv) -> tuple[str, list[str]]:
    head = _git(env.repo, "rev-parse", TEST_BRANCH).stdout.strip()
    changed = _git(env.repo, "diff", "--name-only", f"main...{TEST_BRANCH}").stdout
    return head, changed.split()


def _assert_origin_holds_lane(env: MergeEnv, head: str, files: list[str]) -> None:
    assert files, "the lane must change something for the proof to mean anything"
    differs = _git(env.origin, "diff", "--quiet", head, "main", "--", *files, check=False)
    assert differs.returncode == 0, f"origin main lacks the lane's {files}"


def test_standalone_review_landing_is_on_origin(merge_env: MergeEnv) -> None:
    head, files = _lane_head_and_files(merge_env)

    result = run_merge(merge_env)

    assert result.exit_code == 0, result.stdout + result.stderr
    _assert_origin_holds_lane(merge_env, head, files)


def test_epic_task_landing_is_on_origin(merge_env: MergeEnv) -> None:
    db = merge_env.tmpdir / "test-yoke.db"
    _create_epic_tasks_db(db, task_status="done")
    _insert_canonical_integration_simulation(db)
    machine_home = merge_env.tmpdir / "epic-machine-home"
    machine_home.mkdir()
    (machine_home / "config.json").write_text(
        '{"active_env": "local", "connections": {"local": {"transport": '
        '"local-postgres"}}, "settings": {"ci_registration_timeout": "1", '
        '"ci_poll_interval": "1"}}',
        encoding="utf-8",
    )
    head, files = _lane_head_and_files(merge_env)

    result = run_merge(
        merge_env,
        extra_args=[TEST_BRANCH],
        extra_env={
            "YOKE_DB": str(db),
            "YOKE_DB_INIT_ALLOW": "1",
            "YOKE_MACHINE_HOME": str(machine_home),
        },
    )

    assert result.exit_code == 0, result.stdout + result.stderr
    _assert_origin_holds_lane(merge_env, head, files)


@pytest.mark.parametrize("epic_ref", ["", "YOK-1"])
def test_done_never_selects_a_local_or_direct_landing(epic_ref: str) -> None:
    """Done asks only for host landings; direct and local merges are unreachable."""
    from yoke_core.engines import done_transition_merge_ops as ops

    outcome = mock.Mock(
        exit_code=0, output="", ok=True, warnings=(), landing_pending=False
    )
    with (
        mock.patch(
            "yoke_core.domain.merge_queue_route_selection.route_standalone_landing",
            return_value=outcome,
        ) as standalone,
        mock.patch("yoke_core.engines.merge_worktree.run", return_value=0) as epic,
    ):
        ops._do_merge(1, TEST_BRANCH, "main", epic_ref, Path("/nonexistent"), "yoke")

    if epic_ref:
        assert epic.call_args.args[0].local_merge is False
        standalone.assert_not_called()
    else:
        assert standalone.call_args.kwargs["local_merge"] is False
        epic.assert_not_called()
