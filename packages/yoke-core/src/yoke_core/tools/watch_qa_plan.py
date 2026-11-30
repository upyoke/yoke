"""Command-shaped watcher for ``yoke qa plan run``.

Owns the plan-run line classifier so callers do not author a Monitor
filter per invocation. A plan run is a long host-control sequence:
case boundaries, baseline transitions, operator gates, and frame
checkpoints arrive over minutes. Without a wrapper the caller falls
back to a hand-authored ``tail -f ... | grep``, which has no exit
sentinel.

KIND is ``qa_plan`` (word characters only). The exit sentinel
``watch_tail`` matches is ``^# watch_<kind> exit=<rc>``; a hyphen
here would leave every armed Monitor waiting. The CLI spells the
command ``yoke watch qa-plan``.

Usage::

    yoke watch qa-plan -- --item YOK-1 --transition implemented

    yoke watch qa-plan --print-streaming-pair -- --deployment-run-id RUN \\
        --plan PLAN --project P
"""

from __future__ import annotations

from yoke_core.tools import _watch_message_yield, _watch_streaming_pair

import argparse
import re
import sys
from pathlib import Path
from typing import Sequence

from yoke_core.domain import watch_digest as _watch_digest
from yoke_core.domain import watch_runner as _watch_runner
from yoke_core.domain.watch_throttle import Classification, LineClass

WRAPPER_MODULE = "yoke_core.tools.watch_qa_plan"
KIND = "qa_plan"
DEFAULT_PROG = "watch_qa_plan"
PLAN_RUN_MODULE = "yoke_core.domain.qa_plan_execution_cli"

QA_PLAN_URGENT_RE = re.compile(
    r"(^yoke qa plan run:|TREE-BINDING REFUSAL|"
    r"status relay is temporarily unavailable)",
)
#: A gate a human must answer. Gate lines are sorted-key JSON, so ``event``
#: precedes ``self_approving``. Self-approving gates print the same event with
#: ``"self_approving": true``; they resolve on their own and stay progress.
QA_PLAN_HUMAN_GATE_RE = re.compile(
    r"machine_qa\.operator_gate.*\"self_approving\": false",
)
QA_PLAN_SUMMARY_RE = re.compile(
    r"(^#\s*qa plan run:|walking|awaiting_walk_review|"
    r"QA capture complete|"
    r"^\{.*\"state\":)",
)
QA_PLAN_PROGRESS_RE = re.compile(
    r"(machine_qa\.operator_gate|machine_qa\.heartbeat|"
    r"host_baseline|baseline=|"
    r"requirement=|case_key|"
    r"\"checkpoint\"|frame checkpoint|"
    r"Workflow status:)",
)

QA_PLAN_PROGRESS_PATTERN = re.compile(
    r"|".join(
        (
            QA_PLAN_URGENT_RE.pattern,
            QA_PLAN_SUMMARY_RE.pattern,
            QA_PLAN_PROGRESS_RE.pattern,
        )
    ),
)


def classify_qa_plan_line(line: str) -> Classification:
    """Classify one plan-run output line.

    URGENT first so a failure that also carries a plan token still
    emits immediately, and so does an operator gate a human must
    answer. A self-approving gate is informational progress: it needs
    no action and its code is never forwarded. SUMMARY before PROGRESS
    so the restated outcome and the ``awaiting_walk_review`` handoff
    are not throttled as ordinary progress.
    """
    if QA_PLAN_URGENT_RE.search(line) or QA_PLAN_HUMAN_GATE_RE.search(line):
        return Classification(LineClass.URGENT)
    if QA_PLAN_SUMMARY_RE.search(line):
        return Classification(LineClass.SUMMARY)
    if QA_PLAN_PROGRESS_RE.search(line):
        return Classification(LineClass.PROGRESS)
    return Classification(LineClass.NOISE)


NESTED_INVOCATION_REJECTION_MESSAGE = (
    "watch_qa_plan expects bare `yoke qa plan run` flags after --; "
    "do not include the command itself.\n"
    "Example: yoke watch qa-plan -- --item YOK-1 --transition implemented"
)

_PYTHON_BASENAME_RE = re.compile(r"^python(\d+(\.\d+)?)?$")


def _looks_like_python_executable(token: str) -> bool:
    if token == "sys.executable":
        return True
    from yoke_contracts.process_ancestry import process_basename

    base = process_basename(token)
    return bool(_PYTHON_BASENAME_RE.match(base))


def _is_nested_invocation(args: Sequence[str]) -> bool:
    if len(args) >= 3 and (
        _looks_like_python_executable(args[0])
        and args[1] == "-m"
        and args[2] == PLAN_RUN_MODULE
    ):
        return True
    return list(args[:4]) == ["yoke", "qa", "plan", "run"]


def _plan_run_argv(args: Sequence[str]) -> list[str]:
    return [sys.executable, "-m", PLAN_RUN_MODULE, *list(args)]


HELP_EPILOG = """\
examples:
  yoke watch qa-plan -- --item YOK-1 --transition implemented
      Canonical form. Everything after `--` is forwarded to the plan runner.

  yoke watch qa-plan -- --deployment-run-id RUN --stage STAGE --project P
      A deployment member's own QA stage. Each case runs in a disposable
      checkout pinned to the run's candidate revision and removed after its
      verdict, so no --checkout-path is needed when main has moved on.

  yoke watch qa-plan --print-streaming-pair -- --item YOK-1 --transition implemented
      Print the safe wait and run nothing: a native idle-wake primitive
      gets the background pair; no or unverified idle wake gets the
      foreground invocation to hold open. Run the printed command to
      start the plan run.

Do NOT restate the command in the passthrough — the wrapper supplies it
and rejects both `yoke qa plan run …` and the module form before any
process starts.
"""


def _parse_args(
    argv: Sequence[str],
    prog: str = DEFAULT_PROG,
) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=("Run a QA plan under the shared raw+progress watcher wrapper."),
        epilog=HELP_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    parser.add_argument(
        _watch_runner.PRINT_STREAMING_PAIR_FLAG,
        dest="print_streaming_pair",
        action="store_true",
        help=_watch_streaming_pair.STREAMING_WAIT_HELP,
    )
    _watch_digest.attach_flush_seconds(parser)
    parser.add_argument(
        "--raw-capture",
        type=Path,
        default=None,
        help="Explicit raw capture file path.",
    )
    parser.add_argument(
        "--progress-capture",
        type=Path,
        default=None,
        help="Explicit progress capture file path.",
    )
    ns, passthrough = parser.parse_known_args(list(argv))
    if passthrough and passthrough[0] == "--":
        passthrough = passthrough[1:]
    return ns, passthrough


def _extract_print_streaming_pair(argv: list[str]) -> tuple[list[str], bool]:
    filtered: list[str] = []
    found = False
    for arg in argv:
        if arg == _watch_runner.PRINT_STREAMING_PAIR_FLAG:
            found = True
            continue
        filtered.append(arg)
    return filtered, found


def main(argv: Sequence[str] | None = None, *, prog: str = DEFAULT_PROG) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    raw, print_streaming_pair_flag = _extract_print_streaming_pair(raw)
    raw, flush_seconds = _watch_digest.extract_flush_seconds(raw)
    ns, plan_args = _parse_args(raw, prog)
    if print_streaming_pair_flag:
        ns.print_streaming_pair = True

    if _is_nested_invocation(plan_args):
        print(NESTED_INVOCATION_REJECTION_MESSAGE, file=sys.stderr)
        return 2

    if ns.print_streaming_pair:
        raw_path, progress_path = _watch_runner.mint_capture_paths(KIND)
        return _watch_streaming_pair.print_wait_mode_invocation(
            kind=KIND,
            wrapper_module=WRAPPER_MODULE,
            wrapper_args=plan_args,
            raw_capture=raw_path,
            progress_capture=progress_path,
            wrapper_options=_watch_digest.streaming_pair_options(flush_seconds),
        )

    raw_path, progress_path = _watch_runner.bind_capture_paths(ns, KIND)
    flush = _watch_digest.resolve_flush_seconds(ns, flush_seconds)

    return _watch_runner.run_watcher(
        argv=_plan_run_argv(plan_args),
        classifier=classify_qa_plan_line,
        raw_capture=raw_path,
        progress_capture=progress_path,
        kind=KIND,
        flush_seconds=flush,
        message_yield=_watch_message_yield.in_turn_message_yield(
            kind=KIND,
            wrapper_module=WRAPPER_MODULE,
            wrapper_args=plan_args,
            wrapper_options=_watch_digest.streaming_pair_options(flush_seconds),
            engine_side=True,
        ),
    )


if __name__ == "__main__":  # pragma: no cover — exercised via subprocess
    sys.exit(main())
