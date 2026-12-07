"""Yoke-managed ``statusLine`` in the checkout's ``.claude/settings.local.json``.

Claude states the context window it is serving in exactly one
machine-readable place — the JSON it pipes to the configured status line
command — so an installed project with no status line has no way to attest
``harness_sessions.context_window_tokens`` for any Claude session. This pass
installs Yoke's, which records that window and prints the model, window and
usage in exchange for the slot.

``statusLine`` is single-valued, and the excluded local file outranks the
team's ``.claude/settings.json``, so this seeds it only when neither file
sets the key and never overwrites a status line a team or person authored —
which gives up the attestation, so the install report names that trade.

The manifest records the seeded value. Refresh and uninstall leave a status
line that the operator changed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.files import assert_resolved_targets_within
from yoke_cli.project_install.settings_permissions import (
    CLAUDE_LOCAL_SETTINGS_REL,
    local_record,
    team_settings,
)


#: Bundle key carrying the managed status line command.
MANAGED_STATUS_LINE_KEY = "claude_settings_status_line"

#: Manifest key recording what this pass seeded.
STATUS_LINE_MANIFEST_KEY = "settings_status_line"

_SETTINGS_FIELD = "statusLine"
#: The settings field the status line pass owns.
STATUS_LINE_FIELD = _SETTINGS_FIELD


def _load(target: Path) -> Optional[Dict[str, Any]]:
    if not target.is_file():
        return None
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProjectInstallError(
            f"{target} is not valid JSON ({exc}); repair it before rerunning "
            "`yoke project install`"
        ) from exc
    if not isinstance(payload, dict):
        raise ProjectInstallError(f"{target} must contain a JSON object")
    return payload


def _validate(managed: Any) -> Dict[str, Any]:
    if not isinstance(managed, dict):
        raise ProjectInstallError(f"{MANAGED_STATUS_LINE_KEY} must be an object")
    command = managed.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ProjectInstallError(
            f"{MANAGED_STATUS_LINE_KEY}.command must be a non-empty string"
        )
    if managed.get("type") != "command":
        raise ProjectInstallError(f'{MANAGED_STATUS_LINE_KEY}.type must be "command"')
    return dict(managed)


def _seeded(value: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    record = {"file": CLAUDE_LOCAL_SETTINGS_REL, "seeded": value is not None}
    if value is not None:
        record["value"] = value
    return record


def seeded_here(
    payload: Optional[Dict[str, Any]], prior_record: Any, managed: Any = None
) -> bool:
    """Recognize an unchanged seed, confirming older records on refresh."""
    record = local_record(prior_record)
    expected = record.get("value", managed)
    return (
        bool(record.get("seeded"))
        and expected is not None
        and payload is not None
        and payload.get(_SETTINGS_FIELD) == expected
    )


def _seeds(
    payload: Optional[Dict[str, Any]], team: Optional[Dict[str, Any]] = None
) -> bool:
    """True when neither the local nor the team settings set a status line."""
    return _SETTINGS_FIELD not in {**(team or {}), **(payload or {})}


def apply_settings_status_line(
    repo_root: Path,
    managed: Optional[Dict[str, Any]],
    prior_record: Optional[Dict[str, Any]] = None,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """Seed Yoke's status line when the project has none of its own.

    Returns ``(record, report)``. The record names whether this pass seeded
    the key and the value it wrote.
    """
    if not managed:
        return {}, {"actions": [], "changed": False}
    wanted = _validate(managed)
    assert_resolved_targets_within(
        repo_root,
        [CLAUDE_LOCAL_SETTINGS_REL],
        context="settings status line mutation",
    )
    target = repo_root / CLAUDE_LOCAL_SETTINGS_REL
    payload = _load(target)
    actions: List[str] = []

    if not _seeds(payload, team_settings(repo_root)):
        if seeded_here(payload, prior_record, wanted):
            changed = payload.get(_SETTINGS_FIELD) != wanted
            if changed:
                payload[_SETTINGS_FIELD] = wanted
                _write(target, payload)
                actions.append(
                    f"Updated: {CLAUDE_LOCAL_SETTINGS_REL} (Yoke status line refreshed)"
                )
            else:
                actions.append(
                    f"Exists: {CLAUDE_LOCAL_SETTINGS_REL} (Yoke status line up to date)"
                )
            return _seeded(wanted), {"actions": actions, "changed": changed}
        actions.append(
            "Kept: the project's own Claude statusLine (Claude allows one, "
            "so served context_window_tokens stays unattested for this project)"
        )
        return _seeded(), {"actions": actions, "changed": False}

    payload = dict(payload or {})
    payload[_SETTINGS_FIELD] = wanted
    _write(target, payload)
    actions.append(
        f"Updated: {CLAUDE_LOCAL_SETTINGS_REL} (set statusLine; it records the served "
        "context window and prints model, window and usage)"
    )
    return _seeded(wanted), {"actions": actions, "changed": True}


def preview_settings_status_line(
    repo_root: Path,
    managed: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Plan the status line mutation without writing (review/preview)."""
    if not managed:
        return {"actions": [], "would_change": False}
    _validate(managed)
    payload = _load(repo_root / CLAUDE_LOCAL_SETTINGS_REL)
    if _seeds(payload, team_settings(repo_root)):
        return {
            "actions": [
                f"Would update: {CLAUDE_LOCAL_SETTINGS_REL} (set statusLine; it "
                "records the served context window)"
            ],
            "would_change": True,
        }
    return {
        "actions": [f"Would keep: {CLAUDE_LOCAL_SETTINGS_REL} statusLine (already set)"],
        "would_change": False,
    }


def remove_settings_status_line(
    repo_root: Path,
    record: Optional[Dict[str, Any]],
    *,
    check: bool = False,
) -> Dict[str, Any]:
    """Uninstall pass: remove the status line if it still holds the recorded value.

    *check* reports the same result and writes nothing.
    """
    if not local_record(record).get("value"):
        return {"removed": False}
    assert_resolved_targets_within(
        repo_root,
        [CLAUDE_LOCAL_SETTINGS_REL],
        context="settings status line removal",
    )
    target = repo_root / CLAUDE_LOCAL_SETTINGS_REL
    payload = _load(target)
    if not seeded_here(payload, record):
        return {"removed": False}
    payload.pop(_SETTINGS_FIELD, None)
    if not check:
        _write(target, payload)
    return {"removed": True}


def _write(target: Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline=""
    )


__all__ = [
    "MANAGED_STATUS_LINE_KEY",
    "STATUS_LINE_FIELD",
    "STATUS_LINE_MANIFEST_KEY",
    "apply_settings_status_line",
    "preview_settings_status_line",
    "remove_settings_status_line",
]
