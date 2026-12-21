"""``yoke test-machine exec``: run one ad hoc command on a registered Test Machine.

The endpoint is the test-machine capability's own host and user, read through
the registered ``test_machine.get``; SSH runs from this machine with its
ssh-agent identity. A host another session holds under its QA lease is
refused rather than disturbed mid-run. Otherwise the command holds the host's
lease for its duration (borrowing the caller's own lease when it has one),
powers a stopped cloud machine on, and releases its own lease afterwards; on
a free host that release leaves the session a short hold-over
(``yoke_core.domain.qa_host_holdover``). Cloud machines stay running after
release.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from typing import Any, List

from yoke_contracts.api.function_call import TargetRef
from yoke_cli.commands import _helpers
from yoke_cli.commands._helpers import (
    add_session_arg,
    parse_or_usage_error,
)
from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.transport.dispatcher import build_actor, call_dispatcher
from yoke_cli.transport.test_machine_response_field import read_test_machine_field


EXEC_USAGE = (
    "yoke test-machine exec [--test-machine TEST_MACHINE] [--admin] "
    "[--timeout SECONDS] [--session-id S] -- ARGV..."
)
_REFUSED_EXIT = 1


def _refuse(code: str, message: str, recovery: str) -> int:
    print(f"error: {code}: {message}", file=sys.stderr)
    print(f"recovery: {recovery}", file=sys.stderr)
    return _REFUSED_EXIT


def _lease_refusal(detail: dict[str, Any], session_id: str) -> int | None:
    from yoke_cli.commands.test_machine_desktop_lease import holdover_lapsed

    lease = detail.get("active_lease")
    if (
        not isinstance(lease, dict)
        or lease.get("session_id") == session_id
        or holdover_lapsed(lease)
    ):
        return None
    item = lease.get("item") if isinstance(lease.get("item"), dict) else {}
    holder = f"session {lease.get('session_id')}" + (
        f" for {item['ref']}" if item.get("ref") else ""
    )
    return _refuse(
        "test_machine_leased",
        f"{read_test_machine_field(detail, function_id='test_machine.get')} "
        f"is serially leased by {holder}, and an ad "
        "hoc command could disturb the run it holds the host for",
        "Wait for that lease to release, or ask its holder to run the "
        "command; a QA mission walker uses `yoke qa mission host-command`. "
        "A Command QA case that runs this command declares "
        "`method_config.os` with `host_baselines` or `inherit` (`yoke qa "
        "requirement update`) so it waits for its turn in the host queue.",
    )


def test_machine_exec(args: List[str]) -> int:
    from yoke_harness.test_machine_remote_exec import (
        DEFAULT_EXEC_TIMEOUT_SECONDS,
        RemoteExecRefusal,
        run_remote_command,
    )

    split = args.index("--") if "--" in args else len(args)
    command = args[split + 1 :]
    parser = argparse.ArgumentParser(
        prog="yoke test-machine exec",
        usage=EXEC_USAGE,
        description=(
            "Run one command on a registered Test Machine over SSH, as the "
            "capability's user at its host. The words after `--` reach the "
            "remote login shell exactly as `ssh` sends them. Uses this "
            "machine's ssh-agent identity and pins host keys in a "
            "Yoke-managed known_hosts file; ~/.ssh is never read."
            " Holds the machine's lease for the command (borrowing your own "
            "lease when you hold it), powers a stopped cloud machine on, and "
            "releases its own lease afterwards. On a free host the release leaves this "
            "session a short hold-over, named on stderr with its expiry, that its next "
            "`yoke qa case run` takes before another session's run. Cloud machines stay "
            "running. Another session's lease refuses."
            " Streams stdout and stderr live, retaining only the last 64 KiB "
            "of each for failure diagnosis."
            " On macOS, keychain-backed harness CLIs (claude, cursor-agent) "
            "run through `yoke qa mission host-command --gui-session` "
            "under an awaiting mission's retained lease."
        ),
    )
    parser.add_argument(
        "--test-machine",
        metavar="TEST_MACHINE",
        help="Registered test machine to run on; list them with "
        "yoke test-machine list.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_EXEC_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help="Limit the SSH command to this many positive whole seconds "
        f"(default: {DEFAULT_EXEC_TIMEOUT_SECONDS}). The limit starts after lease and power setup.",
    )
    parser.add_argument(
        "--admin",
        action="store_true",
        help="Run through sudo on macOS or Linux using the machine's stored "
        "desktop_password administrator credential on private stdin. "
        "Output is redacted; the administrator command receives no stdin.",
    )
    add_session_arg(parser)
    parsed = parse_or_usage_error(parser, args[:split], EXEC_USAGE)
    if parsed is None:
        return 2
    if parsed.timeout <= 0:
        print(f"usage: {EXEC_USAGE}", file=sys.stderr)
        print("--timeout must be a positive number of seconds", file=sys.stderr)
        return 2
    if not command:
        print(f"usage: {EXEC_USAGE}", file=sys.stderr)
        print("the remote command goes after `--`", file=sys.stderr)
        return 2
    _helpers.ensure_handlers_loaded()
    actor = build_actor(session_id=parsed.session_id)
    response = call_dispatcher(
        function_id="test_machine.get",
        target=TargetRef(kind="global"),
        payload={"test_machine": parsed.test_machine},
        actor=actor,
    )
    if not response.success or not isinstance(response.result, dict):
        error = response.error
        return _refuse(
            error.code if error else "test_machine_unavailable",
            error.message if error else "test_machine.get returned no machine",
            (error.recovery_hint if error else None)
            or "`yoke test-machine list` names the registered "
            "machines; pass one with --test-machine TEST_MACHINE.",
        )
    detail = response.result
    refused = _lease_refusal(detail, actor.session_id)
    if refused is not None:
        return refused
    settings = detail.get("settings") or {}
    from yoke_cli.commands.test_machine_desktop_lease import desktop_lease

    test_machine = read_test_machine_field(detail, function_id="test_machine.get")
    try:
        admin_options = {}
        if parsed.admin:
            from yoke_harness.test_machine_admin import administrator_password

            admin_options["administrator_password"] = administrator_password(
                project=detail.get("power_project") or "",
                test_machine=test_machine,
                os_name=settings["os"],
            )
        if settings["os"] == "wsl":
            from yoke_contracts.windows_wsl_command import windows_wsl_command

            command = [windows_wsl_command(" ".join(command))]
        elif settings["os"] == "windows":
            from yoke_harness.native_windows.transport import encoded, process_script

            command = [
                "powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand "
                + encoded("$ErrorActionPreference='Stop'; " + process_script(command))
            ]
        with desktop_lease(
            project=detail.get("power_project") or "",
            test_machine=test_machine,
            settings=settings,
            actor=actor,
            reason="test-machine exec",
            detail=detail,
        ):
            completed = run_remote_command(
                host=str(settings["host"]),
                cloud_instance_id=settings.get("cloud_instance_id"),
                user=str(settings["user"]),
                command=command,
                yoke_home=machine_config.yoke_home(),
                timeout=parsed.timeout,
                **admin_options,
            )
    except subprocess.TimeoutExpired:
        return _refuse(
            "test_machine_exec_timeout",
            f"{test_machine} exceeded the SSH time limit ({parsed.timeout} s). "
            "The remote command may still be running.",
            "Check the host for the running command before retrying, "
            "or rerun with a larger `--timeout` if it is safe to repeat.",
        )
    except RemoteExecRefusal as refusal:
        return _refuse(refusal.code, str(refusal), refusal.recovery)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _REFUSED_EXIT
    if parsed.admin and completed.returncode:
        _refuse(
            "test_machine_admin_command_failed",
            f"administrator command exited {completed.returncode}; see the redacted output above",
            "Correct the reported command failure and retry. If sudo rejected "
            "authentication, verify the registered user's sudo rights and "
            "reimport its administrator password with yoke test-machine secret set "
            f"--test-machine {test_machine} --key desktop_password --value-file FILE.",
        )
    if completed.returncode and settings["os"] == "macos":
        from yoke_harness.ssh_mac_gui_session import (
            classify_macos_session_context_failure,
        )

        failure = classify_macos_session_context_failure(completed, ssh_exec=True)
        if failure is not None:
            return _refuse(
                failure.error_code,
                failure.reason + "; this is an SSH session-context failure, "
                "not a sign-in diagnosis",
                "Verify the command through the GUI Terminal bridge first: "
                "`yoke qa mission host-command --execution-id ID "
                "--requirement-id N --gui-session -- ARGV...` under an awaiting "
                "mission's retained lease; diagnose sign-in only if it also "
                "fails there.",
            )
    return int(completed.returncode)


TOOL_SHAPED_SUBCOMMANDS = {("test-machine", "exec"): test_machine_exec}
TOOL_SHAPED_USAGE = {"yoke test-machine exec": EXEC_USAGE}


__all__ = [
    "EXEC_USAGE",
    "TOOL_SHAPED_SUBCOMMANDS",
    "TOOL_SHAPED_USAGE",
    "test_machine_exec",
]
