"""Thin entrypoint for the machine-local hook evaluator.

``yoke hook evaluate`` runs on every harness tool call, ahead of the command
registry (see :mod:`yoke_cli.main`), so this module imports only what the
resident round trip needs. Everything the canonical in-process fallback
needs loads inside that fallback.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
import time
from typing import List

from yoke_cli.commands.adapters.hook_invocation_context import (
    HOOK_ROOT_VARIABLES,
    apply_hook_invocation_context,
)
from yoke_cli.commands.adapters.hook_config_dedup import (
    is_cursor_config_invocation,
    should_skip_config_duplicate,
)
from yoke_contracts.hook_runner.config_owner import CONFIG_OWNER_ENV_VAR
from yoke_contracts.hook_runner.cursor_response import cursor_allow_stdout
from yoke_contracts.hook_diagnostics import format_hook_diagnostic
from yoke_contracts.working_directory import (
    WorkingDirectoryMissing,
    current_directory,
    require_payload_directory,
)


__all__ = ["HOOK_EVALUATE_USAGE", "hook_evaluate"]


HOOK_EVALUATE_USAGE = (
    "yoke hook evaluate <event> [--dry-run] [--harness ID] [--config-owner OWNER]"
)
_HARNESS_HELP = "Harness whose Windows hook set root and identity (Windows form)."
# Below this much remaining budget an in-process fallback cannot finish, so
# the hook allows with the degraded warning instead of starting one.
MINIMUM_FALLBACK_MS = 2000


class HookBudgetExhausted(RuntimeError):
    """The resident failed with too little hook budget left for a fallback."""


def _read_stdin() -> str:
    try:
        return sys.stdin.read()
    except OSError:
        return ""


def _evaluate_inprocess(
    event_name: str,
    stdin_data: str,
    *,
    dry_run: bool,
    cursor_invocation: bool,
    client_timing,
    deadline_monotonic: float,
    fallback_reason: str = "",
    elapsed_ms: list[int] | None = None,
) -> int:
    """Run the canonical chain here, recording what the evaluation cost.

    The measured span deliberately encloses the completion callback, so any
    synchronous telemetry reporting is charged to the phase that performed
    it rather than vanishing between phases.
    """
    from yoke_cli.commands.adapters.hook_inprocess import evaluate_inprocess
    from yoke_cli.hook_client_wall import record_client_wall
    from yoke_cli.invocation_locality import control_plane_locality

    stdout = io.StringIO()
    stderr = io.StringIO()
    started = time.monotonic()
    with (
        control_plane_locality(None),
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
    ):
        exit_code = evaluate_inprocess(
            event_name,
            stdin_data,
            dry_run=dry_run,
            cursor_invocation=cursor_invocation,
            fallback_reason=fallback_reason,
            client_timing_id=client_timing.event_id,
            client_started_monotonic=client_timing.started_monotonic,
            deadline_monotonic=deadline_monotonic,
            on_complete=lambda: record_client_wall(
                client_timing.event_id,
                client_timing.elapsed_ms(),
            ),
        )
    if elapsed_ms is not None:
        elapsed_ms.append(max(0, int((time.monotonic() - started) * 1000)))
    if stdout.getvalue():
        sys.stdout.write(stdout.getvalue())
    if stderr.getvalue():
        sys.stderr.write(stderr.getvalue())
    return exit_code


def _dispatch_hook(args: List[str], stdin_data: str | None = None) -> int:
    from yoke_cli.hook_client_wall import HookClientWall
    from yoke_contracts.hook_budget import (
        TOTAL_TIMEOUT_ENV,
        hook_budget_ms,
        hook_deadline,
    )

    client_timing = HookClientWall.start()
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        prog="yoke hook evaluate",
        usage=HOOK_EVALUATE_USAGE,
    )
    parser.add_argument(
        "event_name",
        help="Hook event name (for example PreToolUse, PostToolUse, Stop).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the ordered hook chain and exit.",
    )
    parser.add_argument(
        "--harness", choices=sorted(HOOK_ROOT_VARIABLES), help=_HARNESS_HELP
    )
    parser.add_argument("--config-owner", help="Hook config owner (Windows form).")
    try:
        parsed = parser.parse_args(args)
    except SystemExit as exc:
        if exc.code == 0:
            raise
        print(f"Usage: {HOOK_EVALUATE_USAGE}", file=sys.stderr)
        return 2
    apply_hook_invocation_context(
        parsed.harness, parsed.event_name, parsed.config_owner, os.environ
    )

    stdin_data = (
        "" if parsed.dry_run else (_read_stdin() if stdin_data is None else stdin_data)
    )
    cursor_invocation = is_cursor_config_invocation(os.environ, stdin_data)
    if (
        not parsed.dry_run
        and os.environ.get(CONFIG_OWNER_ENV_VAR)
        and should_skip_config_duplicate(
            parsed.event_name,
            os.environ,
            stdin_data,
        )
    ):
        # Claude and Codex read empty stdout with exit 0 as a no-op allow;
        # Cursor's gated events need an explicit allow reply.
        stdout = cursor_allow_stdout(parsed.event_name) if cursor_invocation else ""
        if stdout:
            sys.stdout.write(stdout)
        return 0

    # Read before a fallback narrows the budget: the process has one deadline.
    deadline = hook_deadline(os.environ, client_timing.started_monotonic)
    # Unit tests retain a deterministic in-process seam. Resident behavior is
    # exercised by its own process-level tests with this variable removed.
    if parsed.dry_run or os.environ.get("PYTEST_CURRENT_TEST"):
        return _evaluate_inprocess(
            parsed.event_name,
            stdin_data,
            dry_run=parsed.dry_run,
            cursor_invocation=cursor_invocation,
            client_timing=client_timing,
            deadline_monotonic=deadline,
        )

    from yoke_cli.hook_resident_client import (
        ResidentUnavailable,
        evaluate_with_resident,
    )
    from yoke_contracts.hook_resident_health import claim_fallback_warning

    try:
        result = evaluate_with_resident(
            parsed.event_name,
            stdin_data,
            client_timing_id=client_timing.event_id,
            client_started_monotonic=client_timing.started_monotonic,
        )
    except ResidentUnavailable as exc:
        remaining_ms = hook_budget_ms(os.environ) - client_timing.elapsed_ms()
        # A fallback that cannot finish in the remaining budget never starts;
        # the caller allows the call with the degraded warning instead.
        if remaining_ms < MINIMUM_FALLBACK_MS:
            _report_phase_timing(
                resident_wait_ms=exc.resident_wait_ms,
                fallback_ms=None,
                client_timing=client_timing,
                fallback_reason=exc.code,
                always=True,
            )
            raise HookBudgetExhausted(
                f"hook_budget_exhausted: {exc.code}: {exc.detail}; "
                f"resident log {exc.log_path}"
            ) from None
        if claim_fallback_warning(exc.log_path.parent):
            sys.stderr.write(
                f"WARNING: {exc.code}: {exc.detail}; using canonical in-process "
                f"fallback (resident log: {exc.log_path}; "
                "check: yoke watch doctor -- --only hook-resident)\n"
            )
        fallback_ms: list[int] = []
        # The fallback spends only what is left of this process's budget.
        configured = os.environ.get(TOTAL_TIMEOUT_ENV)
        os.environ[TOTAL_TIMEOUT_ENV] = str(max(1, remaining_ms))
        try:
            exit_code = _evaluate_inprocess(
                parsed.event_name,
                stdin_data,
                dry_run=False,
                cursor_invocation=cursor_invocation,
                fallback_reason=exc.code,
                client_timing=client_timing,
                deadline_monotonic=deadline,
                elapsed_ms=fallback_ms,
            )
        finally:
            if configured is None:
                os.environ.pop(TOTAL_TIMEOUT_ENV, None)
            else:
                os.environ[TOTAL_TIMEOUT_ENV] = configured
        # Keep the phase evidence in diagnostics, outside harness chat.
        _report_phase_timing(
            resident_wait_ms=exc.resident_wait_ms,
            fallback_ms=fallback_ms[0] if fallback_ms else None,
            client_timing=client_timing,
            fallback_reason=exc.code,
            always=True,
        )
        return exit_code

    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    _report_phase_timing(
        resident_wait_ms=result.resident_wait_ms,
        fallback_ms=None,
        client_timing=client_timing,
        fallback_reason="",
    )
    return result.exit_code


def hook_evaluate(args: List[str]) -> int:
    """Fail open on infrastructure failure; only a guard that ran may deny."""
    if not args or any(flag in args for flag in ("--dry-run", "--help", "-h")):
        return _dispatch_hook(args)
    from yoke_contracts.hook_runner.degraded import (
        HOOKS_OFF_ENV,
        hooks_off,
        infrastructure_reply,
        plain_allow_stdout,
    )

    raw = _read_stdin()
    event = args[0]
    executor = os.environ.get("YOKE_EXECUTOR") or (
        "codex" if os.environ.get("CODEX_THREAD_ID") else "claude-code"
    )
    if is_cursor_config_invocation(os.environ, raw):
        executor = "cursor"
    from yoke_contracts.hook_runner.folder_scope import folder_scope

    if folder_scope(raw) == "disabled":
        sys.stdout.write(plain_allow_stdout(event, executor))
        return 0
    if hooks_off(os.environ):
        sys.stderr.write(
            format_hook_diagnostic(event, f"Yoke hooks are off ({HOOKS_OFF_ENV}).\n")
        )
        sys.stdout.write(plain_allow_stdout(event, executor))
        return 0
    stdout, stderr = io.StringIO(), io.StringIO()
    try:
        current_directory()
        require_payload_directory(raw)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = _dispatch_hook(args, raw)
    except WorkingDirectoryMissing as exc:
        # The session's folder is gone, not the hook infrastructure: the cause
        # carries its own recovery, so no resident restart or hooks-off advice.
        text, code = infrastructure_reply(event, executor, str(exc), repair=""), 0
    except Exception as exc:  # noqa: BLE001 — no infrastructure failure may block
        if isinstance(exc, HookBudgetExhausted):
            cause = str(exc)
        elif isinstance(exc, ImportError):
            cause = f"hook_infrastructure_unavailable: ImportError: {exc}"
        else:
            cause = f"hook_infrastructure_unavailable: {type(exc).__name__}"
        text, code = infrastructure_reply(event, executor, cause), 0
    else:
        text = stdout.getvalue()
        if stderr.getvalue():
            sys.stderr.write(stderr.getvalue())
    if event == "Stop":
        from yoke_contracts.hook_runner.safety import parse_payload, protect_stop

        text, code = protect_stop(event, parse_payload(raw), text, code, executor)
    if text:
        sys.stdout.write(text)
    return code


def _report_phase_timing(
    *,
    resident_wait_ms: int | None,
    fallback_ms: int | None,
    client_timing,
    fallback_reason: str,
    always: bool = False,
) -> None:
    """Log the phase split when it is wanted, and never fail the hook."""
    try:
        from yoke_cli.hook_phase_timing import (
            HookPhaseTiming,
            phase_timing_requested,
            record_phase_timing,
        )

        if not always and not phase_timing_requested():
            return
        timing = HookPhaseTiming(
            resident_wait_ms=resident_wait_ms,
            fallback_ms=fallback_ms,
            client_wall_ms=(
                client_timing.elapsed_ms() if client_timing is not None else None
            ),
            fallback_reason=fallback_reason,
        )
        record_phase_timing(timing)
    except Exception:  # noqa: BLE001 — diagnostics never block a tool call
        return
