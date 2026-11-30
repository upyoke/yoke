"""Collect finished detached resumes and settle each attempt that started one.

A detached resume is reported the moment it spawns, because the turn it runs
outlives the relay poll that started it. That first report is deliberately
non-terminal, and for a while nothing ever replaced it: a native that refused
in its first second looked exactly like one still reasoning, until the control
plane inferred an outcome from twenty minutes of session silence. The exit
status had been sitting on the machine that started it the whole time.

The supervisor running each resume writes that exit status into the same
capture the native's own words go to, and this module turns it into the
terminal report the attempt has been waiting for. It is harness-agnostic on
purpose: the supervisor that wrote the capture is the same one on every
harness. Custody is shared by every relay on the machine, so each relay
leaves a resume that a sibling started or whose owner it cannot check.
"""

from __future__ import annotations

from dataclasses import dataclass
from yoke_contracts.timestamps import format_instant
from pathlib import Path
from typing import Any, Callable

from yoke_contracts.session_control.resume import (
    RESUME_EXITED_NONZERO_RESULT,
    RESUMED_COMPLETED_RESULT,
    RESUMED_DIED_RESULT,
)
from yoke_harness.session_process_custody import custody_state
from yoke_harness.session_launch_containment import (
    release_supervised_native,
    supervised_records,
)
from yoke_harness.cursor_native_result_usage import fold_native_result_usage
from yoke_harness.session_relay_native_capture_format import NativeCapture
from yoke_harness.session_relay_native_diagnostics import (
    classify_native_failure,
    read_native_capture,
)
from yoke_harness.session_relay_record_ownership import (
    HeldBack,
    records_held_back,
)
from yoke_harness.session_relay_report_delivery import deliver_terminal_report
from yoke_harness.session_relay_report_retry import is_permanent_report_rejection
from yoke_harness.session_relay_runtime import RelayAdapterResult


Dispatcher = Callable[..., Any]


@dataclass(frozen=True)
class SupervisedResume:
    """One detached resume this machine started, and whether it still runs."""

    attempt_id: str
    pid: int
    lease_id: str
    capture_path: Path | None
    diagnostic_ref: str | None
    running: bool
    process_start_time: str = ""
    containment_reason: str = ""


@dataclass(frozen=True)
class FinishedNativeResume:
    """One resume whose process is over, and the report that settles it."""

    attempt_id: str
    lease_id: str
    result: RelayAdapterResult


def _result(
    capture: NativeCapture | None,
    diagnostic_ref: str | None,
) -> RelayAdapterResult:
    """Turn one finished native's own account into this attempt's outcome."""
    exit_code = capture.exit_code if capture is not None else None
    if capture is not None and exit_code == 0:
        return RelayAdapterResult(
            RESUMED_COMPLETED_RESULT,
            evidence={"exit_code": 0, "result_code": RESUMED_COMPLETED_RESULT},
        )
    code = RESUMED_DIED_RESULT if exit_code is None else RESUME_EXITED_NONZERO_RESULT
    evidence: dict[str, Any] = {"result_code": code}
    if exit_code is not None:
        evidence["exit_code"] = exit_code
    if capture is None:
        return RelayAdapterResult(code, evidence=evidence)
    if capture.exit_at is not None:
        evidence["native_exit_at"] = format_instant(capture.exit_at)
    # The capture is already retained under this attempt's own name, so the
    # report carries that reference and the one line the native ended on —
    # never the streams themselves.
    if diagnostic_ref:
        evidence["native_diagnostic_ref"] = diagnostic_ref
    tail = capture.tail
    if tail:
        evidence["native_stderr_tail"] = tail
        evidence["native_error_class"] = classify_native_failure(capture.stderr)
    return RelayAdapterResult(code, evidence=evidence)


def _finished(record: SupervisedResume) -> FinishedNativeResume | None:
    capture = read_native_capture(record.capture_path)
    settled = capture is not None and capture.exited
    if not settled and record.running:
        return None
    if settled:
        # The turn's own token counts leave the native only in the result it
        # printed as it exited, after its last hook had already run. This is
        # the first moment anything can read them; folding is keyed by the
        # result's request id, so a retried report re-reads without
        # re-counting.
        fold_native_result_usage(capture)
    # The process is gone without a settled capture: its supervisor was killed
    # alongside it, or never got far enough to record how the native ended.
    result = _result(capture if settled else None, record.diagnostic_ref)
    evidence = {**dict(result.evidence), "native_pid": record.pid}
    if record.process_start_time:
        evidence["process_start_time"] = record.process_start_time
    if record.containment_reason:
        evidence["containment_reason"] = record.containment_reason
    return FinishedNativeResume(
        record.attempt_id,
        record.lease_id,
        RelayAdapterResult(result.result_code, evidence=evidence),
    )


def supervised_resumes(
    state_dir: Path | None = None,
    *,
    skip: HeldBack = lambda _record: False,
) -> tuple[SupervisedResume, ...]:
    """Project the machine's records onto the resumes ``skip`` does not refuse."""
    resumes: list[SupervisedResume] = []
    for _path, payload in supervised_records(state_dir):
        if str(payload.get("supervision_kind") or "") != "resume" or skip(payload):
            continue
        attempt_id = str(payload.get("launch_id") or "")
        lease_id = str(payload.get("lease_id") or "")
        if not attempt_id or not lease_id:
            continue
        pid = payload.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            continue
        capture = payload.get("capture_path")
        reference = payload.get("diagnostic_ref")
        recorded_start = payload.get("process_start_time")
        reason = payload.get("containment_reason")
        resumes.append(
            SupervisedResume(
                attempt_id=attempt_id,
                pid=pid,
                lease_id=lease_id,
                capture_path=Path(capture) if isinstance(capture, str) else None,
                diagnostic_ref=reference if isinstance(reference, str) else None,
                running=custody_state(payload) != "gone",
                process_start_time=str(recorded_start or ""),
                containment_reason=(
                    str(reason).strip() if isinstance(reason, str) else ""
                ),
            )
        )
    return tuple(resumes)


def finished_native_resumes(
    *,
    state_dir: Path | None = None,
    skip: HeldBack = lambda _record: False,
) -> tuple[FinishedNativeResume, ...]:
    """Return every resume ``skip`` allows whose process has finished running."""
    finished = (_finished(record) for record in supervised_resumes(state_dir, skip=skip))
    return tuple(record for record in finished if record is not None)


def settle_finished_native_resumes(
    dispatcher: Dispatcher,
    function_id: str,
    *,
    relay_id: str,
    machine_id: str,
    state_dir: Path | None,
    custody_state_dir: Path | None = None,
    timeout_s: int,
) -> tuple[str, ...]:
    """Report resumes from machine custody through the relay state directory.

    Hooks and containment share the machine cache, while captures and failed
    report retries live under the selected relay instance's state directory.
    A resume that a sibling started, or whose owner cannot be checked, is left
    alone: only the server that leased it can settle it.
    """
    settled: list[str] = []
    for finished in finished_native_resumes(
        state_dir=custody_state_dir, skip=records_held_back(state_dir)
    ):
        report = deliver_terminal_report(
            dispatcher,
            function_id,
            {
                "relay_id": relay_id,
                "machine_id": machine_id,
                "job_kind": "wake",
                "job_id": finished.attempt_id,
                "lease_id": finished.lease_id,
                "result": finished.result.result_code,
                "evidence": {
                    **dict(finished.result.evidence),
                    "relay_id": relay_id,
                },
            },
            state_dir=state_dir,
            timeout_s=timeout_s,
        )
        if not getattr(report, "success", False) and not is_permanent_report_rejection(
            report
        ):
            # Only failures another poll can resolve retain machine custody.
            continue
        release_supervised_native(finished.attempt_id, state_dir=custody_state_dir)
        settled.append(finished.attempt_id)
    return tuple(settled)


__all__ = [
    "FinishedNativeResume",
    "SupervisedResume",
    "finished_native_resumes",
    "settle_finished_native_resumes",
    "supervised_resumes",
]
