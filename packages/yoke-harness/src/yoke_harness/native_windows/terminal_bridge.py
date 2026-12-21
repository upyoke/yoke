"""Diagnose the native Windows console bridge one capability at a time.

Every row is a capability the bridge really exercises on the test user's
interactive desktop, in precondition order: launch an owned console, type a
command into it and read its output back from the screen buffer, capture the
desktop, then remove everything the diagnosis created. Each failed row names
its own error code and the change that clears it.
"""

import time
from uuid import uuid4

from yoke_contracts.machine_qa_failures import (
    WINDOWS_TERMINAL_LAUNCH_RECOVERY,
    WINDOWS_TERMINAL_LAUNCH_TIMEOUT,
    bounded_machine_qa_diagnostic,
)
from yoke_contracts.machine_qa_host_control import (
    NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS,
)
from yoke_contracts.test_machine_types import HostActionResult
from yoke_harness.native_windows.terminal import WindowsTerminal

LAUNCH_CHECK, INPUT_TRANSCRIPT_CHECK, SCREENSHOT_CHECK, CLEANUP_CHECK = (
    NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS
)
TRANSCRIPT_WAIT_SECONDS = 30
RERUN = "then rerun `yoke test-machine bridge-diagnose`"
LAUNCH_RECOVERY = (
    "Log on and unlock the standard test user and select Windows Console Host "
    "as its default terminal, " + RERUN + "."
)
INPUT_RECOVERY = (
    "Unlock the native desktop and close whatever holds keyboard focus over "
    "the owned console, " + RERUN + "."
)
TRANSCRIPT_RECOVERY = (
    "The typed command never appeared in the console screen buffer inside "
    f"{TRANSCRIPT_WAIT_SECONDS} seconds; check the console at the host for a "
    "stalled or unfocused window, " + RERUN + "."
)
NOT_RUN_RECOVERY = (
    "Not run: the owned console never launched; clear the "
    f"{LAUNCH_CHECK} failure first, " + RERUN + "."
)
CLEANUP_RECOVERY = (
    "Stop the YokeQa console process tree and remove its scheduled task on "
    "the host before releasing the QA lease, " + RERUN + "."
)


class _Diagnosis:
    def __init__(self, control):
        self.secrets = tuple(getattr(control, "secret_values", ()))
        self.checks = []

    def passed(self, name, **evidence):
        self.checks.append({**evidence, "name": name, "ok": True})

    def failed(self, name, error_code, recovery, error=None, **evidence):
        row = {**evidence, "name": name, "ok": False, "error_code": error_code}
        row["recovery"] = recovery
        if error is not None:
            row["detail"] = bounded_machine_qa_diagnostic(str(error), self.secrets)
        self.checks.append(row)

    def result(self):
        failure = next((row for row in self.checks if not row["ok"]), None)
        return HostActionResult(
            failure is None,
            {"checks": self.checks, "terminal_backend": "windows-console"},
            None if failure is None else failure["error_code"],
        )


def _launch(diagnosis, terminal):
    try:
        launched = terminal.launch("$null")
    except RuntimeError as exc:
        diagnosis.failed(
            LAUNCH_CHECK, "windows_terminal_unavailable", LAUNCH_RECOVERY, exc
        )
        return False
    if launched:
        diagnosis.passed(LAUNCH_CHECK, pid=terminal.pid)
    else:
        diagnosis.failed(
            LAUNCH_CHECK, WINDOWS_TERMINAL_LAUNCH_TIMEOUT, WINDOWS_TERMINAL_LAUNCH_RECOVERY
        )
    return launched


def _input_transcript(diagnosis, terminal):
    token = "YOKE_BRIDGE_" + uuid4().hex
    # Typed as two halves so the echoed command line never contains the token;
    # only PowerShell executing the typed input can print it whole.
    command = f"Write-Host ('{token[:12]}'+'{token[12:]}')"
    try:
        if not terminal.send(command):
            diagnosis.failed(
                INPUT_TRANSCRIPT_CHECK, "windows_terminal_input_failed", INPUT_RECOVERY
            )
            return
        seen = terminal.wait_for(token, time.monotonic() + TRANSCRIPT_WAIT_SECONDS)
    except RuntimeError as exc:
        diagnosis.failed(
            INPUT_TRANSCRIPT_CHECK, "windows_terminal_failed", INPUT_RECOVERY, exc
        )
        return
    if seen is None:
        # The screen the wait last saw is the evidence of where the keys went.
        try:
            observed = terminal.transcript()
        except RuntimeError as exc:
            observed = f"unreadable: {exc}"
        diagnosis.failed(
            INPUT_TRANSCRIPT_CHECK,
            "windows_terminal_transcript_timeout",
            TRANSCRIPT_RECOVERY,
            typed=command,
            observed=bounded_machine_qa_diagnostic(
                observed.rstrip(), diagnosis.secrets
            ),
        )
    else:
        diagnosis.passed(INPUT_TRANSCRIPT_CHECK, transcript=token)


def _screenshot(diagnosis, control):
    capture = control.capture_screenshot()
    # Only a screenshot operation carries image artifacts; keep the facts.
    evidence = {
        key: value
        for key, value in capture.evidence.items()
        if key not in ("capture_artifact", "artifact_token")
    }
    if capture.ok:
        diagnosis.passed(SCREENSHOT_CHECK, **evidence)
    else:
        recovery = evidence.pop("recovery", "") or (
            "Unlock the native desktop, " + RERUN + "."
        )
        diagnosis.failed(
            SCREENSHOT_CHECK,
            capture.error_code or "windows_desktop_capture_failed",
            bounded_machine_qa_diagnostic(recovery, diagnosis.secrets),
            **evidence,
        )


def _cleanup(diagnosis, terminal):
    try:
        closed = terminal.close()
    except RuntimeError as exc:
        diagnosis.failed(
            CLEANUP_CHECK, "windows_terminal_cleanup_failed", CLEANUP_RECOVERY, exc
        )
        return
    if closed:
        diagnosis.passed(CLEANUP_CHECK)
    else:
        diagnosis.failed(
            CLEANUP_CHECK, "windows_terminal_cleanup_failed", CLEANUP_RECOVERY
        )


def diagnose_native_terminal(control):
    """Return every native Windows bridge capability as an ordered check row."""
    diagnosis = _Diagnosis(control)
    terminal = WindowsTerminal(control)
    try:
        if _launch(diagnosis, terminal):
            _input_transcript(diagnosis, terminal)
        else:
            diagnosis.failed(
                INPUT_TRANSCRIPT_CHECK,
                "windows_terminal_unavailable",
                NOT_RUN_RECOVERY,
                not_run=True,
            )
        # The desktop capture does not depend on the console, so it always runs.
        _screenshot(diagnosis, control)
    finally:
        _cleanup(diagnosis, terminal)
    return diagnosis.result()


__all__ = ["diagnose_native_terminal"]
