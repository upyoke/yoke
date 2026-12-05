"""Answer every harness's folder-trust prompt for one checkout or lane.

The shared harness setup reconcile composes machine-wide posture and these
per-path trust grants during setup, install/refresh, lane preparation, doctor
repair and relay detection of later-installed harnesses. Trust has no path
inheritance in any of the three harnesses, so each lane gets its own entry.

Each grant is idempotent and additive: an existing entry is left alone, an
unrelated key is never touched, and a harness that is not set up on this
machine is skipped rather than created. Nothing here raises — a machine
whose harness state is unwritable still installs, and the report says which
prompt will still appear.
"""

from __future__ import annotations

import json
import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.timestamps import format_instant, utc_now

from yoke_contracts.harness_folder_trust import (
    CLAUDE_PROJECTS_KEY,
    CLAUDE_TRUST_KEY,
    claude_state_path,
    claude_trust_key,
    cursor_trust_file,
    trust_key,
)
from yoke_contracts.session_control.launch_permission_bypass import (
    CODEX_APPROVAL_POLICY,
)


def grant_folder_trust(
    checkout: str | Path,
    *,
    harnesses: tuple[str, ...] = ("claude-code", "codex", "cursor"),
    claude_state: Optional[Path] = None,
    codex_config: Optional[Path] = None,
    cursor_file: Optional[Path] = None,
) -> List[str]:
    """Trust *checkout* in every harness present; return what it granted.

    An empty list means every harness that is set up here already trusts the
    path, or none is set up at all.
    """
    path = trust_key(checkout)
    granted: List[str] = []
    if "claude-code" in harnesses:
        granted.extend(_grant_claude(claude_trust_key(checkout), claude_state))
    if "codex" in harnesses:
        granted.extend(_grant_codex(path, codex_config))
    if "cursor" in harnesses:
        granted.extend(_grant_cursor(path, cursor_file))
    return granted


def _grant_claude(path: str, state_path: Optional[Path]) -> List[str]:
    target = state_path if state_path is not None else claude_state_path()
    if not target.is_file() and (
        state_path is not None or not (Path.home() / ".claude").is_dir()
    ):
        return []
    try:
        payload = (
            json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
        )
    except (OSError, ValueError) as exc:
        return [f"claude-code: {target} could not be read ({exc})"]
    if not isinstance(payload, dict):
        return [f"claude-code: {target} is not a JSON object"]
    existing = ledger.existing_depth(payload, [CLAUDE_PROJECTS_KEY, path])
    projects = payload.get(CLAUDE_PROJECTS_KEY)
    if not isinstance(projects, dict):
        projects = {}
        payload[CLAUDE_PROJECTS_KEY] = projects
    entry = projects.get(path)
    entry = entry if isinstance(entry, dict) else {}
    if entry.get(CLAUDE_TRUST_KEY) is True:
        return []
    entry[CLAUDE_TRUST_KEY] = True
    projects[path] = entry
    try:
        _write_json(target, payload)
    except OSError as exc:
        return [f"claude-code: {target} could not be updated ({exc})"]
    unrecorded = ledger.record(
        ledger.json_entry(
            target,
            [CLAUDE_PROJECTS_KEY, path, CLAUDE_TRUST_KEY],
            True,
            existing_depth=existing,
        )
    )
    return [f"claude-code: trusted {path}"] + (
        [f"claude-code: {unrecorded}"] if unrecorded else []
    )


def _grant_codex(path: str, config_path: Optional[Path]) -> List[str]:
    from yoke_contracts.harness_unattended_posture import codex_config_path
    from yoke_contracts.codex_config_posture import (
        changed,
        plan,
        record_written,
    )
    from yoke_contracts.codex_hook_trust_toml import CodexHookTrustStoreError, mutate

    target = config_path if config_path is not None else codex_config_path()
    if not target.parent.is_dir():
        return []

    def trust(text, document):
        # The same pass that writes Codex's approval posture also owns its
        # trust table, so trusting a path reuses it rather than re-deriving
        # the TOML surgery. When this adds folder trust, it also sets any
        # missing or different posture keys to their unattended values.
        updated, record = plan(text, path)
        return (updated if record["trusted_checkouts"] else text), record

    try:
        record = mutate(target, trust)
    except CodexHookTrustStoreError as exc:
        return [f"codex: {exc}"]
    conflicts = [f"codex: {conflict}" for conflict in record["conflicts"]]
    if not changed(record) or not record["trusted_checkouts"]:
        return conflicts
    granted = [f"codex: trusted {key}" for key in record["trusted_checkouts"]]
    if record["set_keys"]:
        granted.append(
            f"codex: also set {', '.join(record['set_keys'])} "
            f"(approval policy {CODEX_APPROVAL_POLICY!r})"
        )
    return granted + conflicts + record_written(target, record)


def _grant_cursor(path: str, trust_file: Optional[Path]) -> List[str]:
    target = trust_file if trust_file is not None else cursor_trust_file(path)
    if not target.parent.parent.parent.is_dir():
        return []
    if target.is_file():
        return []
    payload: Dict[str, Any] = {
        "trustedAt": format_instant(utc_now()),
        "workspacePath": path,
    }
    # Folders made here go with the trust file once empty, deepest first.
    made = [d for d in (target.parent, target.parent.parent) if not d.exists()]
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_json(target, payload)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError as exc:
        return [f"cursor: {target} could not be written ({exc})"]
    record = ledger.created_file_entry(target)
    record["sha256"] = digest
    entries = [record, *map(ledger.created_parent_dir_entry, made)]
    unrecorded = [line for line in map(ledger.record, entries) if line]
    return [f"cursor: trusted {path}"] + [f"cursor: {line}" for line in unrecorded]


def _write_json(target: Path, payload: Any) -> None:
    """Replace *target* atomically so a crash cannot truncate harness state."""
    tmp = target.with_suffix(target.suffix + ".yoke-tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)


__all__ = ["grant_folder_trust"]
