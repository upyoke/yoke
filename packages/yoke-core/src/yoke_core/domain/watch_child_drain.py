"""Own a watched child's quiet, progress, timeout and message-yield wakes."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Mapping, Optional, TextIO

from yoke_contracts.designed_wait import DESIGNED_WAIT_PREFIX
from yoke_core.domain import process_group_reaping
from yoke_core.domain.watch_digest import ProgressDigest
from yoke_core.domain.watch_throttle import (
    Classification,
    LineClass,
    ProgressGate,
    annotate_progress_line,
)
from yoke_core.domain.gate_stall_report import handle_quiet_period
from yoke_core.domain.watch_progress_stall import ProgressEmitWatch
from yoke_core.domain.watch_child_source import ChildSource
from yoke_core.domain.watch_message_yield import PULSE_CHECK_SECONDS, MessageYield

QUIET_HEARTBEAT_SECONDS_ENV = "YOKE_WATCH_QUIET_HEARTBEAT_SECONDS"


def quiet_heartbeat_seconds(
    progress_stall_seconds: float,
    env: Mapping[str, str] | None = None,
) -> float:
    """Return the quiet-child notice cadence shared with progress stalls."""
    source = os.environ if env is None else env
    return float(source.get(QUIET_HEARTBEAT_SECONDS_ENV, str(progress_stall_seconds)))


def _emit_digest(
    carried: Optional[str],
    *,
    now: float,
    progress_watch: ProgressEmitWatch,
    emit_immediate: Callable[[str], None],
    progress_value: Optional[float] = None,
) -> None:
    """Emit one released digest line, when the digest released anything."""
    if carried is None:
        return
    progress_watch.note_progress_emit(now, progress_value)
    emit_immediate(carried)


def _block_still_arriving(classifier: object) -> bool:
    """Whether the classifier holds a block that is still receiving lines.

    A stall check must not flush an open fleet report. On a quiet fleet
    the report interval and the stall bound coincide, so flushing the
    opening marker claims the probe ended mid-write and drops the report.
    Classifiers that buffer nothing omit the predicate.
    """
    holding = getattr(classifier, "has_open_block", None)
    return bool(holding()) if callable(holding) else False


def _emit_classifier_held(
    classifier: object,
    *,
    now: float,
    digest: ProgressDigest,
    progress_watch: ProgressEmitWatch,
    emit_immediate: Callable[[str], None],
    partial: bool,
) -> None:
    """Flush a classifier-held block as one progress write, if it has one.

    A partial flush also releases the progress digest, so a run that ends
    inside the window still delivers its bounded summary. Fleet reports
    buffer until they close; other classifiers omit ``flush_held``.
    """
    flush = getattr(classifier, "flush_held", None)
    held = flush(partial=partial) if callable(flush) else None
    if partial or held:
        _emit_digest(
            digest.flush(),
            now=now,
            progress_watch=progress_watch,
            emit_immediate=emit_immediate,
        )
    if not held:
        return
    progress_watch.note_progress_emit(now)
    emit_immediate(held)


def _route_line(
    line: str,
    *,
    now: float,
    classifier: Callable[[str], Classification],
    gate: ProgressGate,
    digest: ProgressDigest,
    raw_f: TextIO,
    progress_watch: ProgressEmitWatch,
    emit_immediate: Callable[[str], None],
    outcome_only: bool,
) -> Optional[str]:
    """Record and emit one child line; return it when it is a summary.

    Live reads and post-exit drains classify, capture and emit identically.
    """
    raw_f.write(line)
    progress_watch.note_output(now)
    classification = classifier(line)
    _emit_classifier_held(
        classifier,
        now=now,
        digest=digest,
        progress_watch=progress_watch,
        emit_immediate=emit_immediate,
        partial=False,
    )
    cls = classification.cls
    # A designed-wait announcement is what makes the silence after it legible,
    # so it reaches the reader in every mode rather than only the raw capture.
    designed_wait = cls is not LineClass.URGENT and DESIGNED_WAIT_PREFIX in line
    if outcome_only:
        # Failed timing stays urgent through the classifier. Other timing
        # lines ride the digest: one wake per window, full text in raw.
        if cls is LineClass.URGENT or designed_wait:
            progress_watch.note_progress_emit(now)
            emit_immediate(line)
        elif line.startswith("Deployment start timing: "):
            _emit_digest(
                digest.add(line),
                now=now,
                progress_watch=progress_watch,
                emit_immediate=emit_immediate,
            )
        return line if cls is LineClass.SUMMARY else None
    if designed_wait:
        cls = LineClass.METADATA
    if cls is LineClass.NOISE:
        return None
    if cls in (LineClass.URGENT, LineClass.SUMMARY, LineClass.METADATA):
        # An immediate line carries the motion that led to it: flushing
        # first means a wake never arrives without its own context.
        _emit_digest(
            digest.flush(),
            now=now,
            progress_watch=progress_watch,
            emit_immediate=emit_immediate,
        )
        progress_watch.note_progress_emit(now)
        emit_immediate(line)
        return line if cls is LineClass.SUMMARY else None
    decision = gate.consider(classification)
    if decision.emit:
        _emit_digest(
            digest.add(annotate_progress_line(line, decision.suppressed_count)),
            now=now,
            progress_watch=progress_watch,
            emit_immediate=emit_immediate,
            progress_value=classification.progress_value,
        )
    return None


def drain_watched_child(
    *,
    proc,
    kind: str,
    classifier: Callable[[str], Classification],
    gate: ProgressGate,
    digest: ProgressDigest,
    raw_f: TextIO,
    progress_f: TextIO,
    out: TextIO,
    emit_immediate: Callable[[str], None],
    pump_tick: Callable[[], None],
    clock: Callable[[], float],
    deadline: float | None,
    timeout_seconds: float | None,
    raw_capture: Path,
    stall_abort_exit: int,
    outcome_only: bool = False,
    message_yield: MessageYield | None = None,
) -> tuple[Optional[int], Optional[str], bool]:
    """Drain until exit, timeout or stall; return (early_exit, summary, timed_out)."""
    assert proc.stdout is not None
    last_summary: Optional[str] = None
    timed_out = False
    progress_watch = ProgressEmitWatch.start(kind, now=clock())
    quiet_seconds = quiet_heartbeat_seconds(progress_watch.stall_seconds)
    # Start of the current quiet window: the last child output or heartbeat.
    # Stall and digest wakes come sooner, so a timed-out read alone is not quiet.
    quiet_since = clock()
    with ChildSource(proc.stdout) as source:
        while True:
            now = clock()
            wait_seconds = progress_watch.next_wait_seconds(
                now, quiet_seconds=quiet_seconds, deadline=deadline
            )
            wait_seconds = min(wait_seconds, max(0.0, quiet_since + quiet_seconds - now))
            # A window that closes while the child is quiet still owes the
            # follower its digest, so the wait cannot outrun the window.
            due_in = digest.seconds_until_flush()
            if due_in is not None:
                wait_seconds = min(wait_seconds, due_in)
            if message_yield:
                wait_seconds = min(wait_seconds, PULSE_CHECK_SECONDS)
            lines = source.read(wait_seconds)
            pump_tick()
            now = clock()
            if digest.seconds_until_flush() == 0.0:
                _emit_digest(
                    digest.flush(),
                    now=now,
                    progress_watch=progress_watch,
                    emit_immediate=emit_immediate,
                )
            if lines is None:
                if proc.poll() is not None:
                    # An exited child is not a drained one. Its last write
                    # and its exit race the select timeout, so breaking here
                    # on the exit alone discards whatever is still in the
                    # pipe — which is exactly the terminal burst a run is
                    # read for: its verdict, its summary, its failure
                    # reason. Read what is ready, then stop.
                    while True:
                        pending = source.read(0)
                        if pending is None:
                            break
                        for line in pending:
                            summary = _route_line(
                                line,
                                now=clock(),
                                classifier=classifier,
                                gate=gate,
                                digest=digest,
                                raw_f=raw_f,
                                progress_watch=progress_watch,
                                emit_immediate=emit_immediate,
                                outcome_only=outcome_only,
                            )
                            if summary is not None:
                                last_summary = summary
                        if source.ended:
                            break
                    break
                if deadline is not None and now >= deadline:
                    process_group_reaping.terminate_process_group(proc)
                    timed_out = True
                    _emit_classifier_held(
                        classifier,
                        now=now,
                        digest=digest,
                        progress_watch=progress_watch,
                        emit_immediate=emit_immediate,
                        partial=True,
                    )
                    timeout_line = (
                        f"# watch_{kind} timed out after "
                        f"{timeout_seconds:g} seconds; "
                        "child process group reaped\n"
                    )
                    raw_f.write(timeout_line)
                    emit_immediate(timeout_line)
                    break
                abort_exit = None
                if now - quiet_since >= quiet_seconds:
                    quiet_since = now
                    abort_exit = handle_quiet_period(
                        root_pid=proc.pid,
                        kind=kind,
                        quiet_seconds=quiet_seconds,
                        emit_immediate=emit_immediate,
                        write_raw=raw_f.write,
                        terminate_child=lambda: (
                            process_group_reaping.terminate_process_group(proc)
                        ),
                        raw_capture=raw_capture,
                        stall_abort_exit=stall_abort_exit,
                        outcome_only=outcome_only,
                    )
                if abort_exit is not None:
                    _emit_classifier_held(
                        classifier,
                        now=now,
                        digest=digest,
                        progress_watch=progress_watch,
                        emit_immediate=emit_immediate,
                        partial=True,
                    )
                    return abort_exit, last_summary, False
            else:
                if lines:
                    quiet_since = now
                for line in lines:
                    summary = _route_line(
                        line,
                        now=now,
                        classifier=classifier,
                        gate=gate,
                        digest=digest,
                        raw_f=raw_f,
                        progress_watch=progress_watch,
                        emit_immediate=emit_immediate,
                        outcome_only=outcome_only,
                    )
                    if summary is not None:
                        last_summary = summary
                if source.ended:
                    break
            # A block still arriving is progress in flight: neither report
            # a stall against it nor tear it open. Abandonment flushes at
            # child exit, timeout, and the quiet-period abort above.
            stall_line = (
                None
                if _block_still_arriving(classifier)
                else progress_watch.report_if_stalled(now)
            )
            if stall_line is not None:
                _emit_classifier_held(
                    classifier,
                    now=now,
                    digest=digest,
                    progress_watch=progress_watch,
                    emit_immediate=emit_immediate,
                    partial=True,
                )
                if kind == "fleet":
                    raw_f.write(stall_line)
                elif not outcome_only:
                    emit_immediate(stall_line)
            if message_yield and message_yield.reap_if_due(proc, lines or ()):
                break
    _emit_classifier_held(
        classifier,
        now=clock(),
        digest=digest,
        progress_watch=progress_watch,
        emit_immediate=emit_immediate,
        partial=True,
    )
    # Timeout stays in-band; stall abort already wrote the exit footer.
    return None, last_summary, timed_out


__all__ = [
    "QUIET_HEARTBEAT_SECONDS_ENV",
    "drain_watched_child",
    "quiet_heartbeat_seconds",
]
