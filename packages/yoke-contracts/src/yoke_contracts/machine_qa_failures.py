"""Typed, bounded failures from credential-local Machine QA execution."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any


MACHINE_QA_DIAGNOSTIC_LIMIT = 512
#: SSH could not reach the Test Machine (connect timeout, refusal, no route).
#: QA records it as the host's failed verification and waits on its line.
SSH_UNAVAILABLE = "ssh_unavailable"
#: Seconds a native Windows console has to report its process after its task starts.
WINDOWS_TERMINAL_LAUNCH_SECONDS = 20
#: The owned console never reported its process, so the case never started.
WINDOWS_TERMINAL_LAUNCH_TIMEOUT = "windows_terminal_launch_timeout"
WINDOWS_TERMINAL_LAUNCH_RECOVERY = (
    "The console task started, but its PowerShell did not report its process "
    f"within {WINDOWS_TERMINAL_LAUNCH_SECONDS} seconds, so nothing ran. On the "
    "host, check the test user's desktop session and the task's history, then "
    "rerun; the cause is not known from this result."
)
_PRIVATE_KEY_BLOCK = re.compile(
    r"-----BEGIN [^-\n]*PRIVATE KEY-----.*?"
    r"-----END [^-\n]*PRIVATE KEY-----",
    re.DOTALL,
)


def bounded_machine_qa_diagnostic(
    value: Any,
    secrets: Sequence[str] = (),
    *,
    tail: bool = False,
) -> str:
    """Redact before keeping one bounded, single-line head or tail excerpt."""
    text = str(value or "")
    for secret in sorted(
        {secret for secret in secrets if secret}, key=len, reverse=True
    ):
        text = text.replace(secret, "[REDACTED]")
    text = _PRIVATE_KEY_BLOCK.sub("[REDACTED]", text)
    text = " ".join(text.split())
    if len(text) <= MACHINE_QA_DIAGNOSTIC_LIMIT:
        return text
    if tail:
        return "…" + text[-(MACHINE_QA_DIAGNOSTIC_LIMIT - 1) :]
    return text[: MACHINE_QA_DIAGNOSTIC_LIMIT - 1] + "…"


class HostControlLocalError(RuntimeError):
    """One executing-machine host-control phase failed with safe evidence."""

    def __init__(
        self,
        *,
        code: str,
        phase: str,
        detail: str,
        recovery_hint: str,
        exit_code: int | None = None,
        stderr: str = "",
        stdout: str = "",
        secrets: Sequence[str] = (),
    ) -> None:
        self.code = code
        self.phase = phase
        self.exit_code = exit_code
        self.stderr = bounded_machine_qa_diagnostic(stderr, secrets)
        self.stdout = bounded_machine_qa_diagnostic(stdout, secrets)
        self.recovery_hint = bounded_machine_qa_diagnostic(recovery_hint, secrets)
        safe_detail = bounded_machine_qa_diagnostic(detail, secrets)
        fields = [f"phase={phase}", f"exit_code={exit_code}"]
        if self.stderr:
            fields.append(f"stderr={self.stderr}")
        if self.stdout:
            fields.append(f"stdout={self.stdout}")
        self.detail = f"{safe_detail} ({'; '.join(fields)})"
        super().__init__(self.detail)


def host_control_failure(
    error: BaseException,
    *,
    phase: str,
) -> tuple[str, str, str]:
    """Classify a local failure without exposing an untrusted exception body."""
    if isinstance(error, HostControlLocalError):
        return error.code, str(error), error.recovery_hint
    return (
        "host_control_local_execution_failed",
        "Local host-control execution failed "
        f"(phase={phase}; error_type={type(error).__name__})",
        "Inspect the named phase, repair that host operation, then retry.",
    )


__all__ = [
    "MACHINE_QA_DIAGNOSTIC_LIMIT",
    "SSH_UNAVAILABLE",
    "WINDOWS_TERMINAL_LAUNCH_RECOVERY",
    "WINDOWS_TERMINAL_LAUNCH_SECONDS",
    "WINDOWS_TERMINAL_LAUNCH_TIMEOUT",
    "HostControlLocalError",
    "bounded_machine_qa_diagnostic",
    "host_control_failure",
]
