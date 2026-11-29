"""Queue landing with a durable handoff and no silent local fallback."""

from __future__ import annotations

import sys
import time
from typing import Any, Callable, Optional

from yoke_contracts.timestamps import format_instant

from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
from yoke_core.domain.github_poll_schedule import (
    PollSchedule,
    STEADY_SCHEDULE,
)
from yoke_core.domain.merge_queue_admission_gates import queue_admission_refusals
from yoke_core.domain.merge_queue_enqueue_verification import (
    red_entry_checks_refusal,
    verify_landing_admitted,
)
from yoke_core.domain.merge_queue_landing_pull_request import (
    ensure_landing_pull_request,
)
from yoke_core.domain.merge_queue_landing_outcome import (
    QueueLandingOutcome,
    close_out,
    fail_landing,
    recorded_landing,
    recorded_landing_covers_candidate,
)
from yoke_core.domain.merge_queue_landing_pending import mark_landing_pending
from yoke_core.domain.merge_queue_landing_wait import (
    DEFAULT_DEADLINE_SECONDS,
    POLL_LINE_PREFIX,
    RECOVERABLE_QUEUE_EXIT_CODE,
    wait_for_queue_landing,
)
from yoke_core.domain.merge_queue_drift_gate import drift_check_before_landing
from yoke_core.domain.merge_queue_review_gate import review_wait
from yoke_core.domain.session_liveness_pump import SessionLivenessPump
from yoke_core.domain.merge_github_queue import (
    READY_TO_ENQUEUE,
    enter_merge_queue,
    mark_ready_for_review,
    read_pr_landing_state,
)
from yoke_core.domain.merge_context import MergeContext

call_dispatcher = get_structured_dispatch().call_dispatcher


def _emit_to_stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def land_item_through_merge_queue(
    ctx: MergeContext,
    *,
    public_ref: str,
    commit_sha: str,
    target: str = "main",
    dispatch: Callable[..., Any] = call_dispatcher,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    schedule: PollSchedule = STEADY_SCHEDULE,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
    resume_command: str = "",
    liveness: Optional[SessionLivenessPump] = None,
    emit: Callable[[str], None] = _emit_to_stderr,
    wait_for_landing: bool = True,
    relay_launched: bool = False,
) -> QueueLandingOutcome:
    """Land one verified item branch through the merge queue.

    A relay-launched caller never waits, whatever it asked for. It is a
    headless command that cannot be prompted again, and a queue landing
    outlasts the turn holding the wait: the wait dies with the turn and
    leaves the branch landed with its item open. Arming and stopping hands
    the landing to the record the control-plane observer already watches,
    and its notice wakes the claim holder for close-out.
    """
    warnings: list[str] = []
    if relay_launched:
        wait_for_landing = False

    # A landing already recorded from GitHub leaves nothing to land only
    # when the current candidate is that landing. Re-reading membership of
    # a pull request the queue has forgotten would refuse a train that
    # already ran, so matching close-out is idempotent bookkeeping. An
    # earlier receipt must not satisfy later uncontained commits.
    recorded_pr, recorded_landed_at = recorded_landing(dispatch, public_ref)
    if recorded_pr and recorded_landed_at:
        coverage = recorded_landing_covers_candidate(
            ctx.repo_root or "", commit_sha, target
        )
        if coverage == "unverifiable":
            short = (commit_sha or "")[:12]
            return fail_landing(
                recorded_pr,
                (
                    f"pull request {recorded_pr} has a recorded landing, "
                    f"but whether candidate {short} "
                    f"is on {target!r} could not be verified. Re-run "
                    "`yoke merge item` from a readable checkout of the "
                    "lane; close-out will not declare this candidate "
                    "delivered"
                ),
                tuple(warnings),
            )
        if coverage == "landed":
            emit(
                f"[phase:landing] pull request {recorded_pr} landed at "
                f"{format_instant(recorded_landed_at)}; closing out from the recorded landing"
            )
            return close_out(
                ctx,
                item_id=public_ref,
                public_ref=public_ref,
                commit_sha=commit_sha,
                pr_num=recorded_pr,
                member_refs=(),
                drift=None,
                resume_command=resume_command,
                warnings=warnings,
                dispatch=dispatch,
            )

    # Only the landed gate declaration owns the live rules.
    # A comparison that could not run rides the batch evidence instead.
    drift = drift_check_before_landing(
        ctx.project or "",
        branch=target,
        public_ref=public_ref,
    )
    if drift.drifted:
        return QueueLandingOutcome(
            ok=False, exit_code=1, error=drift.refusal(ctx.project or "", branch=target)
        )
    warnings.extend(drift.unreadable)

    admission = queue_admission_refusals(
        ctx, public_ref=public_ref, target=target, dispatch=dispatch,
    )
    member_refs = admission.member_refs
    warnings.extend(admission.notes)
    if admission.unreadable or admission.refusal:
        return QueueLandingOutcome(
            ok=False,
            exit_code=1 if admission.unreadable else RECOVERABLE_QUEUE_EXIT_CODE,
            error=admission.unreadable or admission.refusal,
            warnings=tuple(warnings),
        )

    # The verification gate normally opened this pull request already.
    pr_num, pr_err, record_warning = ensure_landing_pull_request(
        ctx,
        public_ref,
        lane_head=commit_sha,
        item_public_ref=public_ref,
    )
    if record_warning:
        warnings.append(record_warning)
    if pr_err:
        return QueueLandingOutcome(ok=False, exit_code=1, error=pr_err)
    # GitHub refuses re-enabling an armed or already-merged pull request.
    pre_state, pre_err = read_pr_landing_state(ctx, pr_num)
    if pre_err:
        warnings.append(pre_err)
    if pre_state is not None and pre_state.draft:
        ready = mark_ready_for_review(ctx, pr_num)
        if not ready.success:
            return fail_landing(pr_num, ready.error_detail, tuple(warnings))
        emit(f"marked PR {pr_num} ready for review")
    already_merged = bool(pre_state is not None and pre_state.merged)
    already_armed = bool(
        pre_state is not None
        and not pre_state.merged
        and not pre_state.closed
        and pre_state.auto_merge_active
    )
    if already_armed:
        red_checks = red_entry_checks_refusal(
            ctx, pr_num, sleep=sleep, lane_head=commit_sha, armed=True
        )
        if red_checks:
            return fail_landing(pr_num, red_checks, tuple(warnings))
        # Arming a ready pull request leaves it with no queue entry; a re-run
        # of that stuck landing enqueues it ("already queued" is success).
        if pre_state.merge_state_status in READY_TO_ENQUEUE:
            entry = enter_merge_queue(ctx, pr_num, expected_head_sha=commit_sha)
            if not entry.success:
                return fail_landing(
                    pr_num, entry.error_detail or "queue entry refused", tuple(warnings)
                )
    if pre_state is None or not (already_merged or already_armed):
        waiting, unreadable = review_wait(ctx, pr_num, commit_sha)
        if unreadable:
            return fail_landing(pr_num, unreadable, tuple(warnings))
        if waiting:
            emit(waiting)
            return QueueLandingOutcome(
                ok=True, exit_code=0, pr_num=pr_num, commit_sha=commit_sha,
                landing_pending=True, warnings=(*warnings, waiting),
            )
        red_checks = red_entry_checks_refusal(
            ctx, pr_num, sleep=sleep, lane_head=commit_sha
        )
        if red_checks:
            return fail_landing(pr_num, red_checks, tuple(warnings))
        refusal = queue_admission_refusals(
            ctx, public_ref=public_ref, target=target, gate="failed train",
            pr_num=pr_num, lane_head=commit_sha,
        ).refusal
        if refusal:
            return QueueLandingOutcome(
                ok=False,
                exit_code=1,
                pr_num=pr_num,
                error=refusal,
                warnings=tuple(warnings),
            )
        entry = enter_merge_queue(ctx, pr_num, expected_head_sha=commit_sha)
        if not entry.success:
            return QueueLandingOutcome(
                ok=False,
                exit_code=1,
                pr_num=pr_num,
                error=entry.error_detail or "queue entry refused",
            )

    # Arming is a request. What the handoff depends on is GitHub reporting
    # that it holds the landing, which the mutation's own success does not.
    if not already_merged:
        not_admitted = verify_landing_admitted(ctx, pr_num, target=target, sleep=sleep)
        if not_admitted:
            return fail_landing(
                pr_num,
                not_admitted,
                tuple(warnings),
                exit_code=RECOVERABLE_QUEUE_EXIT_CODE,
            )

    # Both landing routes hand the observation to the control plane. The
    # explicit waiter keeps its local process alive, but it reads this durable
    # record instead of issuing its own GitHub polls.
    if not already_merged:
        enqueued_at, marker_error = mark_landing_pending(
            public_ref,
            pr_num,
            dispatch=dispatch,
            preserve_existing=already_armed,
        )
        if marker_error:
            return QueueLandingOutcome(
                ok=False,
                exit_code=1,
                pr_num=pr_num,
                error=(
                    f"pull request {pr_num} is armed in the merge queue, but "
                    f"its durable landing marker was not recorded: {marker_error}. "
                    "Repair the control-plane write and re-enter `yoke merge item`; "
                    "the retry converges if GitHub landed it meanwhile."
                ),
                warnings=tuple(warnings),
            )
    else:
        enqueued_at = None

    if not already_merged and not wait_for_landing:
        emit(
            f"[phase:landing] pull request {pr_num} is in the merge queue; "
            "this command is exiting with landing_pending=true. "
            + (
                "You are waiting on landing: stop deliberately and say so. "
                "The landing notice wakes you, and re-running this same "
                "command then completes close-out."
                if relay_launched
                else "Re-enter on a completion message only when the watcher "
                "selected a background-wake route; otherwise run "
                "the same merge through the wake-routed watcher "
                "with --wait"
            )
        )
        return QueueLandingOutcome(
            ok=True,
            exit_code=0,
            pr_num=pr_num,
            commit_sha=commit_sha,
            landing_pending=True,
            enqueued_at=enqueued_at,
            warnings=tuple(warnings),
        )

    # Explicit wait mode keeps the owning session alive through the record wait.
    refusal = wait_for_queue_landing(
        pr_num=pr_num,
        target=target,
        item_id=public_ref,
        public_ref=public_ref,
        resume_command=resume_command,
        dispatch=dispatch,
        sleep=sleep,
        monotonic=monotonic,
        schedule=schedule,
        deadline_seconds=deadline_seconds,
        liveness=liveness,
        emit=emit,
    )
    if refusal is not None:
        return fail_landing(
            pr_num,
            refusal.error,
            tuple(warnings),
            exit_code=refusal.exit_code,
        )

    return close_out(
        ctx,
        item_id=public_ref,
        public_ref=public_ref,
        commit_sha=commit_sha,
        pr_num=pr_num,
        member_refs=member_refs,
        drift=drift,
        resume_command=resume_command,
        warnings=warnings,
        already_merged=already_merged,
        dispatch=dispatch,
    )


__all__ = [
    "DEFAULT_DEADLINE_SECONDS",
    "POLL_LINE_PREFIX",
    "RECOVERABLE_QUEUE_EXIT_CODE",
    "QueueLandingOutcome",
    "land_item_through_merge_queue",
]
