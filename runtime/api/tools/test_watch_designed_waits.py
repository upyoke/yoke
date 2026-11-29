"""Designed deploy and merge waits retain their reasons and continuations."""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_core.domain.deploy_pipeline import EXIT_AWAITING_QA
from yoke_core.domain.deployment_run_completion_preconditions import (
    awaiting_qa_report_lines,
    held_stage_report_lines,
)
from yoke_core.domain.watch_designed_waits import designed_wait
from yoke_core.domain.watch_terminal_outcome import format_terminal_outcome


RUN_ID = "run-20260929-004"
OBLIGATION = "item-qa YOK-1 browser case pending"


def _capture(tmp_path: Path, lines: list[str]) -> Path:
    path = tmp_path / "raw.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_stages_complete_awaiting_qa_is_a_wait_naming_its_continuation(
    tmp_path: Path,
) -> None:
    capture = _capture(tmp_path, awaiting_qa_report_lines(RUN_ID, [OBLIGATION]))

    outcome, watch_exit = format_terminal_outcome(
        kind="deploy", exit_code=EXIT_AWAITING_QA, raw_capture=capture
    )

    assert watch_exit == 0
    assert "outcome: waiting" in outcome
    assert f"child_exit={EXIT_AWAITING_QA}" in outcome
    assert "failure" not in outcome
    assert "terminal cause not diagnosed" not in outcome
    assert "blocking QA unresolved" in outcome
    assert f"yoke deployment-runs get {RUN_ID}" in outcome
    assert "cut the next release from a commit that contains it" in outcome
    assert "remove-item --help" not in outcome


def test_a_final_stage_held_before_it_ran_is_the_same_wait(tmp_path: Path) -> None:
    capture = _capture(
        tmp_path, held_stage_report_lines(RUN_ID, "hosted-release", [OBLIGATION])
    )

    outcome, watch_exit = format_terminal_outcome(
        kind="deploy", exit_code=EXIT_AWAITING_QA, raw_capture=capture
    )

    assert watch_exit == 0
    assert "outcome: waiting" in outcome
    assert f"child_exit={EXIT_AWAITING_QA}" in outcome
    assert "final stage held" in outcome
    assert f"yoke deployment-runs get {RUN_ID}" in outcome
    assert "cut the next release from a commit that contains it" in outcome
    assert "remove-item --help" not in outcome


def test_a_resume_refused_for_skipping_qa_stays_a_failure(tmp_path: Path) -> None:
    """The refusal shares the exit code; only the hold's report makes a wait."""
    capture = _capture(
        tmp_path,
        ["Error: resume cannot skip required scoped QA: item-qa is unsettled"],
    )

    outcome, watch_exit = format_terminal_outcome(
        kind="deploy", exit_code=EXIT_AWAITING_QA, raw_capture=capture
    )

    assert watch_exit == EXIT_AWAITING_QA
    assert "outcome: waiting" not in outcome
    assert "failure: Error: resume cannot skip required scoped QA" in outcome


def test_another_watch_kind_at_the_same_exit_code_is_not_a_wait(
    tmp_path: Path,
) -> None:
    capture = _capture(tmp_path, awaiting_qa_report_lines(RUN_ID, [OBLIGATION]))

    assert (
        designed_wait(kind="merge", exit_code=EXIT_AWAITING_QA, raw_capture=capture)
        is None
    )


def test_a_deploy_failure_exit_is_never_read_as_the_qa_wait(tmp_path: Path) -> None:
    """Only the pipeline's own awaiting-QA exit selects the wait reading."""
    capture = _capture(tmp_path, awaiting_qa_report_lines(RUN_ID, [OBLIGATION]))

    assert designed_wait(kind="deploy", exit_code=1, raw_capture=capture) is None


def test_a_successful_deploy_still_reports_completion(tmp_path: Path) -> None:
    capture = _capture(tmp_path, awaiting_qa_report_lines(RUN_ID, [OBLIGATION]))

    outcome, watch_exit = format_terminal_outcome(kind="deploy", exit_code=0, raw_capture=capture)

    assert watch_exit == 0
    assert "completed successfully" in outcome


@pytest.mark.parametrize("exit_code", [1, 9])
@pytest.mark.parametrize("report", [False, True])
def test_merge_wait_requires_landing_report_and_queue_exit(
    tmp_path: Path, exit_code: int, report: bool
) -> None:
    continuation = "yoke watch merge merge-worktree -- feature main item"
    capture = _capture(
        tmp_path,
        [
            "Full CI passed",
            (
                "landing_pending: pull request 42 is in the merge queue. "
                f"Wait for the landing notice, then re-run `{continuation}` "
                "to record the landing and retire the lane."
                if report
                else "merge_queue_landing_refused: GitHub did not confirm queue entry"
            ),
        ],
    )

    outcome, watch_exit = format_terminal_outcome(
        kind="merge", exit_code=exit_code, raw_capture=capture
    )

    assert watch_exit == exit_code
    if report and exit_code == 9:
        assert "outcome: waiting" in outcome
        assert "failure" not in outcome
        assert "landing_pending:" in outcome
        assert f"continue: {continuation}" in outcome
    else:
        assert "outcome: waiting" not in outcome
        assert "failure:" in outcome


def test_landing_report_without_a_rerun_command_stays_a_failure(tmp_path: Path) -> None:
    capture = _capture(tmp_path, ["landing_pending: missing continuation"])

    assert designed_wait(kind="merge", exit_code=9, raw_capture=capture) is None
