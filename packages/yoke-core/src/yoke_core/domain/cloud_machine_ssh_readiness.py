"""SSH readiness of a cloud Test Machine: one bounded probe, or the boot wait."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Mapping

from yoke_contracts.designed_wait import announce_designed_wait, poll_every
from yoke_contracts.machine_config.capability_secret_store import (
    test_machine_secret_path,
)
from yoke_contracts.machine_qa_failures import SSH_UNAVAILABLE, HostControlLocalError
from yoke_contracts.runtime_ports.test_machine_remote_exec import (
    get_test_machine_remote_exec,
)
from yoke_core.domain.deploy_remote import CommandRunner
from yoke_core.domain.windows_console_readiness import (
    CONSOLE_MISSING,
    CONSOLE_MISSING_EXIT,
    windows_console_readiness_command,
)

SSH_WAIT_SECONDS = 600
SSH_LOGIN_SECONDS = 60
# One login attempt that decides whether a held host needs its cloud read.
SSH_PROBE_SECONDS = 30
SSH_POLL_SECONDS = 10.0
SSH_PROBE_OPTIONS = (
    "LogLevel=ERROR",
    "ConnectTimeout=10",
    "BatchMode=yes",
)


def emit_stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def _readiness_command(os_name: str, user: str) -> tuple[str, str | None]:
    """The login probe and its stdin: on a WSL host, the WSL Python host facts use.

    A freshly booted Windows host accepts a login long before WSL can start
    Python inside the 20 seconds host control allows its first command.
    """
    if os_name == "windows":
        return windows_console_readiness_command(user), None
    if os_name != "wsl":
        return "exit", None
    from yoke_contracts.windows_wsl_command import (
        windows_wsl_command,
        windows_wsl_input,
    )

    reader, framed = windows_wsl_input("/usr/bin/python3 -c pass", None)
    return windows_wsl_command(reader), framed


def _login_probe(settings: Mapping[str, str]) -> tuple[list[str], str | None] | None:
    """The key login argv and stdin, or None without the machine-local key.

    The stdin is always text, never None: an inherited stdin would let ssh
    consume the payload the calling host command is about to send.
    """
    key = test_machine_secret_path(settings["resource_name"], "ssh_private_key")
    if not key.exists():
        return None
    argv = ["ssh", "-i", str(key)]
    argv += [part for option in SSH_PROBE_OPTIONS for part in ("-o", option)]
    argv += get_test_machine_remote_exec().host_key_options(settings)
    command, probe_input = _readiness_command(settings["os"], settings["user"])
    return argv + [f"{settings['user']}@{settings['host']}", command], probe_input or ""


def host_answers_ssh(
    settings: Mapping[str, str], runner: CommandRunner | None = None
) -> bool:
    """One bounded login attempt; True when the host accepts it.

    A native Windows host whose console session is missing still answers SSH.
    """
    login = _login_probe(settings)
    if login is None:
        return False
    argv, probe_input = login
    try:
        result = (runner or CommandRunner()).run(
            argv, input_text=probe_input, timeout=SSH_PROBE_SECONDS
        )
    except subprocess.TimeoutExpired:
        return False
    return result.ok or (
        settings["os"] == "windows" and result.returncode == CONSOLE_MISSING_EXIT
    )


def wait_for_ssh_login(
    project: str,
    settings: Mapping[str, str],
    emit: Callable[[str], None] = emit_stderr,
    *,
    runner: CommandRunner | None = None,
    timeout_s: int = SSH_WAIT_SECONDS,
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Wait for a key login and, on native Windows, the autologon console.

    Without the machine-local key there is nothing to try: the host-control
    runner then refuses with its own credential recovery.
    """
    login = _login_probe(settings)
    if login is None:
        return
    argv, probe_input = login
    name, host, user = settings["resource_name"], settings["host"], settings["user"]
    native_windows = settings["os"] == "windows"
    waiting_for = f"Test Machine {name} to accept an SSH login on {host}"
    if native_windows:
        waiting_for += f" and start {user}'s console session"
    announce_designed_wait(
        waiting_for,
        max_wait_seconds=timeout_s,
        cadence=poll_every(SSH_POLL_SECONDS),
        write=emit,
    )
    started = clock()
    deadline = started + timeout_s
    runner = runner or CommandRunner()
    last_error = "no attempt"
    console_missing = ssh_ready = False
    while (remaining := deadline - clock()) > 0:
        probe_timeout = min(SSH_LOGIN_SECONDS, remaining)
        try:
            result = runner.run(argv, input_text=probe_input, timeout=probe_timeout)
        except subprocess.TimeoutExpired:
            console_missing = False
            last_error = f"login timed out after {probe_timeout:g}s"
        else:
            console_missing = native_windows and result.returncode == CONSOLE_MISSING_EXIT
            if (result.ok or console_missing) and not ssh_ready:
                emit(f"  Test Machine {name} accepts SSH logins on {host}")
                ssh_ready = True
            if result.ok:
                if native_windows:
                    emit(f"  Test Machine {name}: {user} signed in at its console after {clock() - started:.1f}s")
                return
            limit = 450 if console_missing else 300
            last_error = (result.stderr or result.stdout).strip()[-limit:] or (
                f"ssh exited {result.returncode}"
            )
        delay = min(SSH_POLL_SECONDS, deadline - clock())
        if delay > 0:
            sleeper(delay)
    if console_missing:
        # Keep SSH and desktop access available to diagnose a broken autologon.
        details = ' '.join(last_error.removeprefix(CONSOLE_MISSING).split())
        emit(
            f"{CONSOLE_MISSING}: Test Machine {name} booted but {user} never signed "
            f"in at its console within {timeout_s}s; autologon failed: rerun Windows "
            "desktop provisioning (see the native Windows desktop guide)"
            + (f"; {details}" if details else "")
        )
        return
    raise HostControlLocalError(
        code=SSH_UNAVAILABLE,
        phase="power",
        detail=f"Test Machine {name} is running but refused SSH logins on {host} for "
        f"{timeout_s}s ({last_error})",
        recovery_hint="confirm Tailscale is running, the controller resolves the "
        "registered MagicDNS name and sshd is running, then rerun",
    )


__all__ = ["host_answers_ssh", "wait_for_ssh_login"]
