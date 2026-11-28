"""Lease-authorized client-local host command for exploratory walkers."""

from __future__ import annotations

from yoke_contracts.public_ref import parse_public_item_ref
from yoke_contracts.process_ancestry import process_basename

import argparse
import json
import re
import sys
from typing import Optional

from yoke_contracts.api.function_call import TargetRef


PROG = "yoke qa mission host-command"
# Yoke commands that can sit in a browser approval for its full lifetime.
_APPROVAL_WAITING_COMMANDS = frozenset({"setup", "connect", "onboard"})
_YOKE_EXECUTABLES = frozenset({"yoke", "{yoke_bin}"})
# Agent mode prints its next question as JSON and returns instead of waiting.
_NON_WAITING_FLAGS = ("--agent", "--answer")


_REASON_CODE = re.compile(r"[a-z][a-z0-9_]*")


def _named_failure(exc: Exception) -> str:
    """Name a failure's code and recovery without echoing an untrusted body.

    Host-control errors carry bounded, secret-redacted detail; a bare reason
    code (``windows_admin_staging_prepare_failed``) is safe to print. Any
    other exception text may hold command arguments, so only its type shows.
    """
    from yoke_contracts.machine_qa_failures import HostControlLocalError

    kind = type(exc).__name__
    if isinstance(exc, HostControlLocalError):
        return (
            f"local execution failed ({kind}: {exc.code}): {exc}; "
            f"recovery: {exc.recovery_hint}"
        )
    text = str(exc).strip()
    if _REASON_CODE.fullmatch(text):
        return f"local execution failed ({kind}: {text})"
    return f"local execution failed ({kind})"


def approval_wait_warning(command: list[str], timeout_seconds: int) -> str | None:
    """Name a timeout that would stop a Yoke command mid browser approval.

    The command is stopped when the timeout passes, so an approval the human
    has not finished yet is abandoned along with it. Agent mode never waits.
    """
    from yoke_contracts.machine_authorization import CODE_TTL_SECONDS

    if timeout_seconds >= CODE_TTL_SECONDS:
        return None
    if any(value.split("=", 1)[0] in _NON_WAITING_FLAGS for value in command):
        return None
    for index, value in enumerate(command[:-1]):
        if (
            process_basename(value) in _YOKE_EXECUTABLES
            and command[index + 1] in _APPROVAL_WAITING_COMMANDS
        ):
            return (
                f"{PROG}: warning: host_command_timeout_below_approval_wait: "
                f"`{command[index + 1]}` can wait up to {CODE_TTL_SECONDS}s for a "
                f"browser approval, but --timeout-seconds is {timeout_seconds}; "
                "the command is stopped at the timeout. Pass --timeout-seconds "
                f"{CODE_TTL_SECONDS} or more (at most 900) when it may wait."
            )
    return None


def _target(parsed: argparse.Namespace) -> TargetRef:
    if parsed.item is not None:
        prefix, sequence = parse_public_item_ref(parsed.item)
        if prefix is None or sequence is None:
            raise ValueError("public_item_ref_required: pass --item PREFIX-N")
        return TargetRef(
            kind="item", public_ref=f"{prefix}-{sequence}", project_id=parsed.project
        )
    return TargetRef(kind="global", project_id=parsed.project)


def add_mission_subject_arguments(parser: argparse.ArgumentParser) -> None:
    """Declare how every mission client command addresses its lease."""
    parser.add_argument("--item")
    parser.add_argument("--project")
    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--requirement-id", type=int, required=True)
    parser.add_argument("--session-id")


def resolve_mission_contract(
    parsed: argparse.Namespace,
    *,
    prog: str,
) -> Optional[dict]:
    """Return the awaiting mission's execution contract, or print why not."""
    from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
    build_actor = get_structured_dispatch().build_actor
    from yoke_core.domain.qa_composed_dispatch import call_qa_function

    try:
        target = _target(parsed)
    except ValueError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return None
    response = call_qa_function(
        function_id="test_machine.mission.access",
        target=target,
        payload={
            "execution_id": parsed.execution_id,
            "requirement_id": parsed.requirement_id,
            **(
                {"test_machine": parsed.test_machine}
                if getattr(parsed, "test_machine", None)
                else {}
            ),
            **(
                {"cleanup": "begin", "run_id": parsed.run_id}
                if prog == "yoke qa mission walk-end"
                else {}
            ),
        },
        actor=build_actor(session_id=parsed.session_id),
    )
    if not response.success:
        code = response.error.code if response.error else "unknown"
        message = response.error.message if response.error else ""
        print(f"{prog}: {code}: {message}", file=sys.stderr)
        return None
    parsed.cleanup_lease = bool((response.result or {}).get("cleanup_lease"))
    # An older server omits restore_proven; walk-end then restores as before.
    parsed.restore_proven = bool((response.result or {}).get("restore_proven"))
    # A stopped walk keeps its host for cleanup; an older server omits this.
    if (response.result or {}).get("stop_notice"):
        print(f"{prog}: {response.result['stop_notice']}", file=sys.stderr)
    # An older server omits the run id; walk-start then prints without it.
    parsed.mission_run_id = (response.result or {}).get("run_id")
    contract = (response.result or {}).get("execution")
    if not isinstance(contract, dict):
        print(f"{prog}: no execution contract", file=sys.stderr)
        return None
    return contract


def add_windows_arguments(parser: argparse.ArgumentParser) -> None:
    """Native Windows only; each is checked against the walk's lease."""
    parser.add_argument(
        "--fixture",
        metavar="NAME",
        help=(
            "Apply a machine-wide fixture as SYSTEM instead of running a command: "
            "grant-admin, system-proxy-root-ca, applocker, task-scheduler-restricted "
            "or second-user. Every reset undoes every fixture before it restores."
        ),
    )
    parser.add_argument("--undo", action="store_true", help="With --fixture, undo it.")
    parser.add_argument(
        "--elevated",
        action="store_true",
        help="Run as the test user with its administrator grant (apply --fixture grant-admin first).",
    )
    parser.add_argument(
        "--second-user",
        action="store_true",
        help=(
            "Run as the second local user over SSH; with --gui-session, as a "
            "one-shot S4U task, since that user has no console session."
        ),
    )


def run_fixture(parser: argparse.ArgumentParser, parsed: argparse.Namespace, command: list[str]) -> int:
    """Apply or undo one fixture through the walk's lease and print its verify records."""
    if command or parsed.elevated or parsed.second_user or parsed.gui_session:
        parser.error("--fixture takes no command, --elevated, --second-user or --gui-session")
    contract = resolve_mission_contract(parsed, prog=PROG)
    if contract is None:
        return 2
    try:
        from yoke_core.domain.agent_mission_host_fixture import (
            execute_agent_mission_host_fixture,
        )
        from yoke_core.domain.machine_qa_host_control import (
            register_test_machine_host_control,
        )

        register_test_machine_host_control()
        result = execute_agent_mission_host_fixture(contract, name=parsed.fixture, undo=parsed.undo)
    except Exception as exc:
        print(f"{PROG}: {_named_failure(exc)}", file=sys.stderr)
        records = getattr(exc, "records", None)
        if records:
            print(json.dumps({"verify_records": records}, sort_keys=True))
        return 2
    print(json.dumps({"execution_id": parsed.execution_id, "requirement_id": parsed.requirement_id, **result}, sort_keys=True))
    return 0


def run(args: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog=PROG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Run one argv-shaped command through an awaiting mission's "
            "retained Test Machine lease. Only ARGV is forwarded: the host "
            "command's stdin is closed, so input piped into this command "
            "never reaches the host."
        ),
        epilog=(
            "Parked walkers: a walk you parked on instruction stops "
            "heartbeating, and if the park outlives the session the stale "
            "sweep settles the execution. This command then refuses with "
            "agent_mission_access_failed, and that refusal carries the exact "
            "`yoke qa plan run ... --continue-mission` command that resumes "
            "the walk on the same host without re-running its baseline. Run "
            "the command the refusal names; do not start a fresh plan run, "
            "which resets the host and destroys the state you walked into.\n\n"
            "Native Windows: ARGV starts the named executable directly without "
            "a shell, so a bare `yoke` does not find the installed yoke.cmd "
            "shim. Pass the shim by its full path, for example "
            "-- %USERPROFILE%\\.local\\bin\\yoke.cmd --version, with the "
            "test user's profile folder written out."
        ),
    )
    add_mission_subject_arguments(parser)
    parser.add_argument(
        "--test-machine",
        metavar="TEST_MACHINE",
        help="Declared case host to command; defaults to the retained driver host.",
    )
    parser.add_argument("--gui-session", action="store_true")
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=60,
        help=(
            "Seconds before the command and every process under it are stopped "
            "(1..900, default 60). A Yoke setup, connect or onboard call that may "
            "wait on browser approval needs 600 or more."
        ),
    )
    add_windows_arguments(parser)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    parsed = parser.parse_args(args)
    command = list(parsed.command)
    if command and command[0] == "--":
        command = command[1:]
    if parsed.fixture is not None:
        return run_fixture(parser, parsed, command)
    if parsed.undo:
        parser.error("--undo applies only with --fixture NAME")
    if (
        not command
        or len(command) > 64
        or any(not value or len(value) > 4096 for value in command)
    ):
        parser.error("ARGV must contain 1..64 non-empty bounded arguments")
    if not 1 <= parsed.timeout_seconds <= 900:
        parser.error("--timeout-seconds must be between 1 and 900")

    warning = approval_wait_warning(command, parsed.timeout_seconds)
    if warning is not None:
        print(warning, file=sys.stderr)
    contract = resolve_mission_contract(parsed, prog=PROG)
    if contract is None:
        return 2
    try:
        from yoke_core.domain.machine_qa_local_execution import (
            execute_agent_mission_host_command,
        )
        from yoke_core.domain.machine_qa_host_control import (
            register_test_machine_host_control,
        )

        from yoke_core.domain.agent_mission_host_fixture import require_native_windows

        # Refuse a Windows-only flag before the host is touched.
        for flag, chosen in (("--elevated", parsed.elevated), ("--second-user", parsed.second_user)):
            if chosen:
                require_native_windows(dict(contract.get("settings") or {}), flag)
        register_test_machine_host_control()
        result = execute_agent_mission_host_command(
            contract,
            argv=command,
            gui_session=parsed.gui_session,
            timeout_seconds=parsed.timeout_seconds,
            elevated=parsed.elevated,
            second_user=parsed.second_user,
        )
    except Exception as exc:
        print(f"{PROG}: {_named_failure(exc)}", file=sys.stderr)
        return 2
    payload = {
        "execution_id": parsed.execution_id,
        "requirement_id": parsed.requirement_id,
        "command_arity": len(command),
        **result,
    }
    print(json.dumps(payload, sort_keys=True))
    return int(result["exit_code"])


def main(argv: Optional[list[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


__all__ = [
    "add_mission_subject_arguments",
    "approval_wait_warning",
    "main",
    "resolve_mission_contract",
    "run",
]


if __name__ == "__main__":  # pragma: no cover - module adapter
    raise SystemExit(main())
