"""Done refuses while a landing is pending: armed or in review is not landed.

Both routes Done lands through can answer success with ``landing_pending``:
the merge queue waiting on review, and the per-item review route waiting on
its request. Done must stop with the designed-wait exit, keep the lane, and
never reach the satisfiers, the done status or cleanup.
"""

from __future__ import annotations

import json
from unittest import mock

import pytest

from runtime.api.engines._done_transition_test_helpers import (  # noqa: F401
    _insert_item,
    dt_db,
)
from runtime.api.engines.done_transition_post_test_support import _patch_run_internals
from yoke_core.domain import merge_queue_route_selection as selection
from yoke_core.domain.merge_delivery_route import DeliveryRoute
from yoke_core.domain.merge_queue_landing_outcome import QueueLandingOutcome
from yoke_core.domain.merge_queue_landing_wait import RECOVERABLE_QUEUE_EXIT_CODE
from yoke_core.domain.standalone_item_merge_review import waiting_outcome
from yoke_core.engines import done_transition
from yoke_core.engines import done_transition_runner

ITEM = 81
REF = f"YOK-{ITEM}"


def _queue_pending(reason: str):
    def patches(stack):
        stack.enter_context(
            mock.patch.object(
                selection,
                "route_admission",
                return_value=selection.RouteAdmission(declares_queue=True),
            )
        )
        stack.enter_context(
            mock.patch.object(selection, "queue_lane_head", return_value=("abc", ""))
        )
        stack.enter_context(
            mock.patch.object(
                selection,
                "land_item_through_merge_queue",
                return_value=QueueLandingOutcome(
                    ok=True,
                    exit_code=0,
                    pr_num="7",
                    commit_sha="abc",
                    landing_pending=True,
                    warnings=(f"{reason}: pull request 7 waits",),
                ),
            )
        )
        stack.enter_context(
            mock.patch.object(selection, "_find_worktree", return_value="")
        )

    return patches


def _review_pending(stack):
    stack.enter_context(
        mock.patch.object(
            selection, "route_admission", return_value=selection.RouteAdmission()
        )
    )
    stack.enter_context(
        mock.patch.object(
            selection,
            "resolve_delivery",
            return_value=DeliveryRoute(review=True, reason="review"),
        )
    )
    stack.enter_context(
        mock.patch.object(
            selection,
            "merge_standalone_branch",
            return_value=waiting_outcome(
                output="", commit_sha="abc", touched=(), warnings=()
            ),
        )
    )


@pytest.mark.parametrize(
    "route",
    [
        pytest.param(_queue_pending("review_waiting"), id="queue-review-waiting"),
        pytest.param(
            _queue_pending("review_changes_requested"), id="queue-changes-requested"
        ),
        pytest.param(_review_pending, id="non-queue-review-waiting"),
    ],
)
def test_pending_landing_stops_done_and_keeps_the_lane(dt_db, route, capsys):  # noqa: F811
    db_path, _ = dt_db
    _insert_item(db_path, ITEM, status="implementing", worktree=REF)
    repo_root = db_path.parent
    update_status = mock.Mock(return_value=True)
    cleanup = mock.Mock(return_value=True)

    with _patch_run_internals(
        repo_root,
        _check_merge_guard=False,
        _update_status_to_done=update_status,
        _cleanup_stale_branches=cleanup,
    ) as stack:
        route(stack)
        satisfiers = stack.enter_context(
            mock.patch.object(done_transition_runner, "check_done_satisfiers")
        )
        rc = done_transition.run(ITEM)

    assert rc == RECOVERABLE_QUEUE_EXIT_CODE
    captured = capsys.readouterr()
    out, err = captured.out, captured.err
    assert "landing_pending:" in err
    assert f"`yoke merge item {REF}`" in err
    satisfiers.assert_not_called()
    update_status.assert_not_called()
    cleanup.assert_not_called()
    result_file = next(
        line.split("=", 1)[1]
        for line in out.splitlines()
        if line.startswith("RESULT_FILE=")
    )
    with open(result_file, encoding="utf-8") as handle:
        recorded = json.load(handle)
    assert recorded["merge_ran"] is False
    assert recorded["exit_code"] == RECOVERABLE_QUEUE_EXIT_CODE
