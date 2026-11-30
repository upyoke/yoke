"""Replace one CI run whose jobs never started.

Two shapes reach here: a run GitHub left pending without creating any jobs
(``ci_run_never_started``, force-cancelled first), and a run that concluded
after its jobs were cancelled or failed to start before any runner took
them (``ci_job_not_started``, already over). Neither is a verdict, so each
is replaced once rather than recorded as a test failure.

This is also where the gate starts waiting, so it is where the wait is
recorded: the process polling the run dies with the turn that started it,
and the recorded wait is what lets the control-plane sweep deliver the
verdict afterwards. A replacement supersedes the run it replaces, so a
recovery leaves the session owed one verdict rather than two.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from yoke_core.domain import (
    qa_case_ci_covering_run,
    qa_case_ci_lane,
    qa_case_ci_progress,
    qa_case_ci_superseded_run,
)
from yoke_core.domain.ci_job_outcome import CI_JOB_NOT_STARTED
from yoke_core.domain.ci_job_start_recovery import ask_operator, recovery_blocked
from yoke_core.domain.github_actions_run_stall import (
    CI_RUN_NEVER_STARTED_REASON,
)


@dataclass(frozen=True)
class AwaitedWorkflowRun:
    """The final run identity and poll result after bounded recovery."""

    run_id: str
    run_url: str
    source: str
    exit_code: int
    output: str


def _pending_without_jobs(output: str) -> bool:
    return CI_RUN_NEVER_STARTED_REASON in str(output or "")


def _never_started(output: str) -> bool:
    return _pending_without_jobs(output) or (
        f"failed:{CI_JOB_NOT_STARTED}" in str(output or "")
    )


def _joined_output(*parts: str) -> str:
    return "\n".join(part for part in parts if part)


def _resolve_wait(run_id: str, exit_code: int, output: str) -> None:
    """Drop the wake once this process has already printed success or failure."""
    from yoke_core.domain.qa_case_ci_conclusion import conclusion_from_poll
    from yoke_core.domain.session_ci_wait_record import resolve_received_wait

    resolve_received_wait(
        run_id=run_id,
        conclusion=conclusion_from_poll(exit_code, output),
    )


def _record_wait(
    requirement_id: int,
    *,
    repo: str,
    run_id: str,
    head_sha: str,
    supersedes_run_id: str = "",
) -> None:
    """Make this run's verdict reachable if the turn awaiting it ends."""
    from yoke_core.domain.session_ci_wait_record import record_ci_run_wait
    from yoke_core.domain.session_ci_wait_schema import CI_WAIT_QA_CASE

    warning = record_ci_run_wait(
        repo=repo,
        run_id=run_id,
        kind=CI_WAIT_QA_CASE,
        head_sha=head_sha,
        continue_command=f"yoke qa case run --requirement-id {requirement_id}",
        supersedes_run_id=supersedes_run_id,
    )
    if warning:
        qa_case_ci_progress.announce_wait_not_recorded(requirement_id, warning)


def await_with_one_redispatch(
    *,
    requirement_id: int,
    project: str,
    repo: str,
    workflow: str,
    branch: str,
    head_sha: str,
    run_id: str,
    run_url: str,
    source: str,
    timeout_seconds: int,
    inputs: Optional[Mapping[str, str]] = None,
) -> AwaitedWorkflowRun:
    """Await *run_id*, replacing it once when its jobs never start.

    The replacement carries the same candidate ``inputs`` the superseded
    dispatch did, so a recovery proves the same producer candidate rather
    than quietly falling back to the workflow's own defaults.
    """
    _record_wait(requirement_id, repo=repo, run_id=run_id, head_sha=head_sha)
    exit_code, output = qa_case_ci_lane.await_workflow(
        project=project,
        repo=repo,
        run_id=run_id,
        timeout_seconds=timeout_seconds,
    )
    qa_case_ci_progress.announce_poll_ended(requirement_id, run_id=run_id)
    if _never_started(output) and recovery_blocked(output):
        output = ask_operator(repo=repo, run_id=run_id, output=output)
        return AwaitedWorkflowRun(run_id, run_url, source, exit_code, output)
    if not _never_started(output):
        _resolve_wait(run_id, exit_code, output)
        return AwaitedWorkflowRun(
            run_id,
            run_url,
            source,
            exit_code,
            output,
        )

    if _pending_without_jobs(output):
        qa_case_ci_superseded_run.force_cancel_run(
            project=project,
            repo=repo,
            run_id=run_id,
        )
    qa_case_ci_progress.announce_never_started_retry(
        requirement_id,
        repo=repo,
        run_id=run_id,
    )
    replacement_id = qa_case_ci_lane.dispatch_workflow(
        project=project,
        repo=repo,
        workflow=workflow,
        branch=branch,
        request_id=qa_case_ci_covering_run.candidate_request_id(head_sha),
        timeout_seconds=timeout_seconds,
        inputs=inputs,
    )
    replacement_url = qa_case_ci_progress.announce_run(
        requirement_id,
        repo=repo,
        run_id=replacement_id,
        source=qa_case_ci_covering_run.DISPATCHED,
    )
    _record_wait(
        requirement_id,
        repo=repo,
        run_id=replacement_id,
        head_sha=head_sha,
        supersedes_run_id=run_id,
    )
    replacement_code, replacement_output = qa_case_ci_lane.await_workflow(
        project=project,
        repo=repo,
        run_id=replacement_id,
        timeout_seconds=timeout_seconds,
    )
    qa_case_ci_progress.announce_poll_ended(requirement_id, run_id=replacement_id)
    if _never_started(replacement_output) and recovery_blocked(replacement_output):
        replacement_output = ask_operator(
            repo=repo, run_id=replacement_id, output=replacement_output,
        )
        return AwaitedWorkflowRun(
            replacement_id, replacement_url, qa_case_ci_covering_run.DISPATCHED,
            replacement_code, _joined_output(output, replacement_output),
        )
    if not _never_started(replacement_output):
        _resolve_wait(replacement_id, replacement_code, replacement_output)
        return AwaitedWorkflowRun(
            replacement_id,
            replacement_url,
            qa_case_ci_covering_run.DISPATCHED,
            replacement_code,
            _joined_output(output, replacement_output),
        )

    if _pending_without_jobs(replacement_output):
        qa_case_ci_superseded_run.force_cancel_run(
            project=project,
            repo=repo,
            run_id=replacement_id,
        )
    failure = qa_case_ci_progress.announce_never_started_terminal(
        requirement_id,
        repo=repo,
        run_id=replacement_id,
    )
    return AwaitedWorkflowRun(
        replacement_id,
        replacement_url,
        qa_case_ci_covering_run.DISPATCHED,
        1,
        _joined_output(output, replacement_output, failure),
    )


__all__ = ["AwaitedWorkflowRun", "await_with_one_redispatch"]
