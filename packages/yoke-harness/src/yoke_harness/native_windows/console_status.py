"""Read what the console-return task last recorded, over plain SSH.

The lab account reads the record with an ordinary SSH command rather than an
interactive desktop task, because the console may be missing at read time.
"""

from __future__ import annotations

from dataclasses import dataclass
import json

from yoke_harness.native_windows.console_setup import CONSOLE_TASK_VERSION, STATUS_PATH
from yoke_harness.native_windows.transport import quote

MISSING = "YOKE_CONSOLE_STATUS_MISSING"
STALE = "console-return task missing or stale: re-provision this lab"
STALE_RECOVERY = (
    "Rerun Windows desktop provisioning for this lab, reboot the host once, "
    "then rerun yoke test-machine verify."
)
READ_RECOVERY = (
    "Check that SSH to the host works for the lab account, then rerun yoke test-machine verify."
)
READ = (
    f"$path={quote(STATUS_PATH)}\n"
    f"if (Test-Path -LiteralPath $path -PathType Leaf) {{ [IO.File]::ReadAllText($path) }} "
    f"else {{ '{MISSING}' }}"
)


@dataclass(frozen=True)
class ConsoleTaskStatus:
    current: bool
    summary: str
    # True when SSH could not read the record, so its age is unknown.
    read_failed: bool = False


def read_task_status(control):
    """Return the task's last record, or why it cannot be trusted."""
    result = control._run(READ, timeout=20)
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip()[-400:]
        return ConsoleTaskStatus(
            False,
            f"console-return task status could not be read over SSH (exit "
            f"{result.returncode}): {detail}",
            read_failed=True,
        )
    return describe(result.stdout.strip())


def describe(text):
    if text == MISSING:
        return ConsoleTaskStatus(False, STALE)
    try:
        record = json.loads(text)
    except ValueError:
        record = None
    if not isinstance(record, dict):
        return ConsoleTaskStatus(False, f"{STALE} (status.json is not a status record)")
    version = record.get("version")
    if version != CONSOLE_TASK_VERSION:
        return ConsoleTaskStatus(
            False, f"{STALE} (status version {version}, expected {CONSOLE_TASK_VERSION})"
        )
    prefix = f"console-return task v{version}"
    if "started" in record and "ended" not in record:
        return ConsoleTaskStatus(
            True,
            f"{prefix}: last run started at {record['started']} and never finished: "
            "Task Scheduler terminated it",
        )
    if "ended" in record:
        tscon = record.get("tscon_exit_code")
        return ConsoleTaskStatus(
            True,
            f"{prefix}: last run {record.get('started')} to {record['ended']}: "
            f"{record.get('outcome')}; tscon exit "
            f"{'not run' if tscon is None else tscon}; lab session after: "
            f"{record.get('session_state')}",
        )
    return ConsoleTaskStatus(
        True, f"{prefix}: registered at {record.get('registered')}; it has not run since"
    )
