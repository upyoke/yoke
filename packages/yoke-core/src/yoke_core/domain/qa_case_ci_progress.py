"""Live stderr progress for a Command-method QA case running on CI."""

from __future__ import annotations

import contextlib
import sys
from collections.abc import Iterator
from typing import TextIO

from yoke_contracts.refusal_recovery import compose_refusal

from yoke_core.domain.ci_job_outcome import CI_JOB_NOT_STARTED

PROGRESS_PREFIX = "# qa case run:"


class _FlushingWriter:
    """Forward writes and flush immediately so a polling line is observable."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def write(self, text: str) -> int:
        written = self._stream.write(text)
        self._stream.flush()
        return written

    def flush(self) -> None:
        self._stream.flush()


def _emit(message: str, *, stream: TextIO | None = None) -> None:
    print(
        f"{PROGRESS_PREFIX} {message}",
        file=sys.stderr if stream is None else stream,
        flush=True,
    )


def announce_dispatch(
    requirement_id: int,
    *,
    repo: str,
    workflow: str,
    branch: str,
    stream: TextIO | None = None,
) -> None:
    """Name a dispatch before its GitHub run id is available."""
    _emit(
        f"requirement={requirement_id} dispatching {workflow} on "
        f"{repo}@{branch}; no run id yet",
        stream=stream,
    )


def announce_covering_wait(
    requirement_id: int,
    *,
    repo: str,
    head_sha: str,
    next_poll_seconds: float,
    stream: TextIO | None = None,
) -> None:
    """Name one wait for GitHub to mint a pull-request run."""
    _emit(
        f"requirement={requirement_id} waiting for a covering run on "
        f"{repo}@{head_sha[:12]}; no run id yet; "
        f"next poll={next_poll_seconds:g}s",
        stream=stream,
    )


def announce_run(
    requirement_id: int,
    *,
    repo: str,
    run_id: str,
    html_url: str = "",
    source: str,
    stream: TextIO | None = None,
) -> str:
    """Name the run this case is about, and how it came to be the one.

    ``source`` is one of
    :mod:`yoke_core.domain.qa_case_ci_covering_run`'s values, so the
    stderr stream and the recorded evidence agree about whether this
    invocation dispatched the run, attached to one already in flight, or
    adopted one that had already concluded.
    """
    run_url = html_url or f"https://github.com/{repo}/actions/runs/{run_id}"
    _emit(
        f"requirement={requirement_id} {source} run={run_id} {run_url}",
        stream=stream,
    )
    _emit(
        f"inspect every failed job, as soon as it finishes, with "
        f"`yoke github-actions failed-log {repo} {run_id} --project <project>`",
        stream=stream,
    )
    _emit(
        f"cancel with `yoke github-actions run cancel {repo} {run_id} "
        "--project <project>`; this gate force-cancels a run that never "
        "starts and redispatches it",
        stream=stream,
    )
    # A backgrounded invocation reads exactly like an interrupted one, and
    # the recovery line below is what an agent reaches for when it cannot
    # tell them apart. Say which this is before naming the recovery.
    _emit(
        f"requirement={requirement_id} this gate outlives a single "
        "tool-call budget, so a harness moving this invocation to the "
        "background or handing back a continuation handle is normal and is "
        "NOT an interruption: the run above keeps going and this process "
        "keeps polling it. Continue this invocation through whatever "
        "continuation surface your harness declares rather than starting a "
        "second one",
        stream=stream,
    )
    _emit(
        f"requirement={requirement_id} once this process really is gone, "
        f"re-run `yoke qa case run --requirement-id {requirement_id}`: the "
        "run above is looked up by its exact commit before anything is "
        "rebased, so an unchanged candidate rejoins that run instead of "
        "superseding it",
        stream=stream,
    )
    return run_url


def announce_resumed_candidate(
    requirement_id: int,
    *,
    repo: str,
    branch: str,
    head_sha: str,
    run_id: str,
    stream: TextIO | None = None,
) -> None:
    """Say the lane kept its candidate because a run already covers it."""
    _emit(
        f"requirement={requirement_id} resuming run={run_id} already covering "
        f"{repo}@{branch} {head_sha[:12]}; not rebasing, so this candidate is "
        "not superseded and no second suite is dispatched",
        stream=stream,
    )


def announce_resume_probe_failed(
    requirement_id: int,
    *,
    detail: str,
    stream: TextIO | None = None,
) -> None:
    """Name an unreachable covering-run lookup before the rebase."""
    _emit(
        f"requirement={requirement_id} could not check for a run already "
        f"covering this candidate ({detail}); rebasing as usual — the same "
        "lookup runs again below and records its failure",
        stream=stream,
    )


def announce_superseded_run_cancelled(
    *,
    repo: str,
    branch: str,
    run_id: str,
    stream: TextIO | None = None,
) -> None:
    """Record the older pull-request run the rebased gate force-cancelled."""
    _emit(
        f"force-cancelled superseded run={run_id} repo={repo} branch={branch}",
        stream=stream,
    )


def announce_never_started_retry(
    requirement_id: int,
    *,
    repo: str,
    run_id: str,
    stream: TextIO | None = None,
) -> None:
    """Name the one automatic replacement for a run that never started."""
    _emit(
        f"requirement={requirement_id} {CI_JOB_NOT_STARTED} run={run_id} "
        f"repo={repo}; no job started, so the run has no verdict; "
        "redispatching once",
        stream=stream,
    )


def announce_never_started_terminal(
    requirement_id: int,
    *,
    repo: str,
    run_id: str,
    stream: TextIO | None = None,
) -> str:
    """Emit and return the named no-verdict after the replacement also stalls."""
    message = compose_refusal(
        f"requirement={requirement_id} {CI_JOB_NOT_STARTED} run={run_id} repo={repo}; the automatic redispatch also started no job, so there is still no verdict.",
        recovery=f"re-dispatch — re-run the QA case, which dispatches a fresh run on the same commit. If runs keep starting no job, open https://github.com/{repo}/actions to see why (runner labels, pool capacity)",
    )
    _emit(message, stream=stream)
    return message


def announce_poll_ended(
    requirement_id: int, *, run_id: str, stream: TextIO | None = None
) -> None:
    """Say the gate stopped polling, so a watch no longer interrupts it."""
    _emit(
        f"requirement={requirement_id} run={run_id} polling ended; "
        "handling its result",
        stream=stream,
    )


def announce_wait_not_recorded(
    requirement_id: int,
    warning: str,
    *,
    stream: TextIO | None = None,
) -> None:
    """Say that a stopped turn will not be woken with this run's verdict."""
    _emit(
        f"requirement={requirement_id} {warning}; this run's verdict will not "
        "wake a stopped turn — re-run the case to adopt the concluded run",
        stream=stream,
    )


@contextlib.contextmanager
def relay_poll_output(stream: TextIO | None = None) -> Iterator[None]:
    """Relay legacy poll narration to flushed stderr for the QA JSON CLI."""
    target = sys.stderr if stream is None else stream
    with contextlib.redirect_stdout(_FlushingWriter(target)):
        yield


__all__ = [
    "PROGRESS_PREFIX",
    "announce_covering_wait",
    "announce_dispatch",
    "announce_never_started_retry",
    "announce_never_started_terminal",
    "announce_poll_ended",
    "announce_resume_probe_failed",
    "announce_resumed_candidate",
    "announce_run",
    "announce_superseded_run_cancelled",
    "announce_wait_not_recorded",
    "relay_poll_output",
]
