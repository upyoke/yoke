"""``HC-cursor-approval-posture``: Cursor's machine approval settings.

Cursor's approval gates for Yoke commands live in machine-level settings that
no project file reaches, so this check reads what it can and always names the
exact settings to change rather than only reporting that something is off.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector

# Machine-level Cursor CLI config. Settings-level approval mode lives in
# Cursor's own preferences and cannot be installed from a project repo, so
# the check reads what it can and teaches the rest.
_USER_CLI_CONFIG = Path("~/.cursor/cli-config.json")

# The zero-prompt posture Yoke recommends, stated as the operator actions
# that produce it. Kept as prose (not a config write) because these knobs
# are machine-level and operator-owned.
POSTURE_REMEDIATION = (
    "Recommended Yoke posture for Cursor — set these in Cursor's own "
    "settings (Approvals / Execution mode):\n"
    "  1. Execution mode: Run Everything (parity with the maximum-bypass "
    "posture Yoke machines already run for other harnesses).\n"
    "  2. If you keep Auto-review instead, add `yoke *`, `git *`, and "
    "`gh *` to the command allowlist and set network mode to allow your "
    "Yoke control-plane and GitHub origins.\n"
    "  3. Do not clear ~/.cursor/cli-config.json permissions.deny entries "
    "you authored deliberately — they still apply.\n"
    "Yoke's PreToolUse hook chain remains the enforcement layer in every "
    "mode; a hook deny holds even under --force."
)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _user_cli_config() -> Optional[Dict[str, Any]]:
    path = _USER_CLI_CONFIG.expanduser()
    if not path.is_file():
        return None
    try:
        payload = _read_json(path)
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def hc_cursor_approval_posture(
    conn, args: DoctorArgs, rec: RecordCollector,
) -> None:
    name = "cursor-approval-posture"
    desc = "Machine-level Cursor approval settings match the zero-prompt posture"
    payload = _user_cli_config()
    if payload is None:
        rec.record(
            name, desc, "WARN",
            f"{_USER_CLI_CONFIG} is absent or unreadable, so the machine-level "
            "approval posture cannot be confirmed.\n" + POSTURE_REMEDIATION,
        )
        return
    permissions = payload.get("permissions")
    permissions = permissions if isinstance(permissions, dict) else {}
    allow = permissions.get("allow")
    allow = allow if isinstance(allow, list) else []
    deny = permissions.get("deny")
    deny = deny if isinstance(deny, list) else []
    findings: List[str] = []
    if not any(str(entry).startswith("Shell(yoke") for entry in allow):
        findings.append(
            f"{_USER_CLI_CONFIG} permissions.allow does not allow the yoke "
            "command family, so an Auto-review session prompts on every call"
        )
    if deny:
        findings.append(
            f"{_USER_CLI_CONFIG} permissions.deny carries {len(deny)} entry(s); "
            "confirm none of them cover the yoke, git, or gh families"
        )
    if findings:
        rec.record(
            name, desc, "WARN",
            "; ".join(findings) + "\n" + POSTURE_REMEDIATION,
        )
        return
    rec.record(
        name, desc, "PASS",
        f"{_USER_CLI_CONFIG} allows the yoke command family with no deny "
        "entries to reconcile",
    )


from yoke_project_checks._declare import (  # noqa: E402
    self_project_checks,
)

PROJECT_HEALTH_CHECKS = self_project_checks(
    (
        "cursor-approval-posture",
        "Machine-level Cursor approval settings match the zero-prompt posture",
        hc_cursor_approval_posture,
    ),
)


__all__ = [
    "POSTURE_REMEDIATION",
    "PROJECT_HEALTH_CHECKS",
    "hc_cursor_approval_posture",
]
