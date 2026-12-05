"""Client-side harness presence for install persist and the upsert adapter.

Lives in the CLI package so product install never imports ``yoke_core``.
The hook glue is each harness's machine hooks file
(:mod:`yoke_contracts.harness_machine_hooks`). Codex is approved only when
every normalized hook handler matches the ``trusted_hash`` stored for every
literal spelling of its hooks file.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from yoke_contracts.harness_posture_read import posture_state
from typing import Any, Optional

from yoke_contracts.codex_hook_trust import (
    codex_hooks_are_approved,
    normalized_codex_hook_hashes,
)
from yoke_contracts.codex_hook_trust_toml import entries_for, read_trust_state
from yoke_contracts.harness_folder_trust import codex_path_spellings
from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness


def _machine_glue(harness_id: str) -> Path:
    """The harness's machine hooks file, where Yoke installs its hooks."""
    return machine_hooks_for_harness(harness_id).user_config_path()


def _exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _dir_present(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _json_object(path: Path) -> tuple[Optional[dict[str, Any]], bool]:
    if not _exists(path):
        return None, False
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None, True
    if not isinstance(payload, dict):
        return None, True
    return payload, False


def _codex_report(checkout: Path) -> Optional[dict[str, Any]]:
    home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    config_present = _dir_present(home) or _exists(home / "config.toml")
    hooks = _machine_glue("codex")
    glue_present = _exists(hooks)
    payload, malformed = _json_object(hooks) if glue_present else (None, False)
    if glue_present and payload is not None and "hooks" not in payload:
        malformed = True
    if payload is not None and normalized_codex_hook_hashes(payload) is None:
        malformed = True
    approval = "not_applicable"
    if glue_present:
        state, _ = read_trust_state(home / "config.toml")
        approval = (
            "approved"
            if all(
                codex_hooks_are_approved(payload, entries_for(state, Path(spelling)))
                for spelling in codex_path_spellings(hooks)
            )
            else "unapproved"
        )
    if not (config_present or glue_present):
        return None
    return {
        "harness_id": "codex",
        "unattended_posture": posture_state("codex"),
        "glue_present": glue_present,
        "glue_malformed": malformed,
        "config_present": config_present,
        "project_entry_present": False,
        "approval_state": approval,
    }


def _claude_config_path() -> Path:
    explicit = os.environ.get("CLAUDE_CONFIG_PATH")
    if explicit:
        return Path(explicit).expanduser()
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        return Path(config_dir).expanduser() / ".claude.json"
    return Path.home() / ".claude.json"


def _claude_ran_here(checkout: Path) -> bool:
    payload, malformed = _json_object(_claude_config_path())
    if malformed or not payload:
        return False
    projects = payload.get("projects")
    if not isinstance(projects, dict):
        return False
    candidates = {str(checkout), str(checkout.expanduser())}
    try:
        candidates.add(str(checkout.expanduser().resolve()))
    except OSError:
        pass
    return any(key in projects for key in candidates)


def _claude_report(checkout: Path) -> Optional[dict[str, Any]]:
    config_path = _claude_config_path()
    config_present = _exists(config_path) or _dir_present(config_path.parent)
    payload, malformed = _json_object(_machine_glue("claude-code"))
    glue_present = payload is not None or malformed
    project_entry = _claude_ran_here(checkout)
    if not (config_present or glue_present or project_entry):
        return None
    return {
        "harness_id": "claude-code",
        "unattended_posture": posture_state("claude-code"),
        "glue_present": glue_present,
        "glue_malformed": malformed,
        "config_present": config_present,
        "project_entry_present": project_entry,
        "approval_state": "not_applicable",
    }


def _cursor_report(checkout: Path) -> Optional[dict[str, Any]]:
    config_present = _dir_present(Path.home() / ".cursor")
    payload, malformed = _json_object(_machine_glue("cursor"))
    glue_present = payload is not None or malformed
    if not (config_present or glue_present):
        return None
    return {
        "harness_id": "cursor",
        "unattended_posture": posture_state("cursor"),
        "glue_present": glue_present,
        "glue_malformed": malformed,
        "config_present": config_present,
        "project_entry_present": False,
        "approval_state": "not_applicable",
    }


def collect_harness_inventory(checkout: str | Path) -> list[dict[str, Any]]:
    root = Path(checkout)
    reports: list[dict[str, Any]] = []
    for report in (_codex_report(root), _claude_report(root), _cursor_report(root)):
        if report is not None:
            reports.append(report)
    return reports


def collect_pack_prerequisite_inventory(
    checkout: str | Path,
) -> list[dict[str, Any]]:
    """Return installed Pack tool readiness for this machine and checkout."""
    from yoke_cli.packs.prerequisites import collect_installed_pack_prerequisites

    return collect_installed_pack_prerequisites(checkout)


__all__ = ["collect_harness_inventory", "collect_pack_prerequisite_inventory"]
