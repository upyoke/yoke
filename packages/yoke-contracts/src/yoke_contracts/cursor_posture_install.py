"""Write the unattended posture into Cursor's own ``cli-config.json``.

Cursor keeps model choice, display preferences, and auth cache in the same
file as the two keys that decide whether it stops to ask before running a
command. This pass always sets those two to unattended values and preserves
unrelated settings. What the keys are and why lives in
:mod:`yoke_contracts.harness_unattended_posture`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.owner_private_path import write_owner_private
from yoke_contracts.harness_unattended_posture import (
    CURSOR_APPROVAL_MODE,
    CURSOR_APPROVAL_MODE_KEY,
    CURSOR_SANDBOX_CONTAINER,
    CURSOR_SANDBOX_MODE,
    CURSOR_SANDBOX_MODE_KEY,
    cursor_config_path,
)


def _load(target: Path) -> Optional[Dict[str, Any]]:
    """Config object, or ``None`` when Cursor is not set up on this machine."""
    if not target.parent.is_dir():
        return None
    if not target.is_file():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def plan(config: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Return the config the unattended posture requires, plus what changed."""
    record: Dict[str, Any] = {"set_keys": []}
    updated = dict(config)
    current = updated.get(CURSOR_APPROVAL_MODE_KEY)
    if current != CURSOR_APPROVAL_MODE:
        updated[CURSOR_APPROVAL_MODE_KEY] = CURSOR_APPROVAL_MODE
        record["set_keys"].append(CURSOR_APPROVAL_MODE_KEY)
    sandbox = updated.get(CURSOR_SANDBOX_CONTAINER)
    sandbox = dict(sandbox) if isinstance(sandbox, dict) else {}
    mode = sandbox.get(CURSOR_SANDBOX_MODE_KEY)
    if mode != CURSOR_SANDBOX_MODE:
        sandbox[CURSOR_SANDBOX_MODE_KEY] = CURSOR_SANDBOX_MODE
        updated[CURSOR_SANDBOX_CONTAINER] = sandbox
        record["set_keys"].append(
            f"{CURSOR_SANDBOX_CONTAINER}.{CURSOR_SANDBOX_MODE_KEY}"
        )
    return updated, record


def configure_cursor_unattended_posture(
    *,
    config_path: Optional[Path] = None,
) -> List[str]:
    """Set Cursor's approval and sandbox keys; return what it reports.

    An empty list means nothing to say: Cursor is absent, or already
    unattended.
    """
    target = config_path if config_path is not None else cursor_config_path()
    if _load(target) is None:
        return []
    return ledger.recorded_write("cursor", target, lambda: _write(target))


def _write(target: Path) -> List[str]:
    created = not target.is_file()
    config = _load(target)
    if config is None:
        return []
    updated, record = plan(config)
    actions: List[str] = []
    matching = [dotted for dotted in _MANAGED if dotted not in record["set_keys"]]
    adopted = [dotted for dotted in matching if ledger.adopt(ledger.json_entry(
        target, dotted.split("."), _value_at(config, dotted.split(".")),
        existing_depth=ledger.existing_depth(config, dotted.split(".")[:-1]),
    ))]
    if adopted:
        actions.append(f"cursor: recorded unattended keys already in {target} ({', '.join(adopted)})")
    if record["set_keys"]:
        try:
            # Cursor keeps its auth cache in this file, so it is written
            # owner-private (0600, or a protected owner-only DACL) whatever
            # the existing permissions read as; a write that cannot be made
            # private is refused and the file is left as it was.
            write_owner_private(target, json.dumps(updated, indent=2) + "\n")
        except OSError as exc:
            return [f"cursor: {target} could not be updated ({exc})"]
        actions.append(
            f"cursor: enabled unattended mode in {target} "
            f"({', '.join(record['set_keys'])})"
        )
        if created:
            # Uninstall removes the file Yoke created once its keys are gone.
            ledger.record(ledger.json_container_entry(target, []))
        for dotted in record["set_keys"]:
            keys = dotted.split(".")
            ledger.record(
                ledger.json_entry(
                    target,
                    keys,
                    _value_at(updated, keys),
                    existing_depth=ledger.existing_depth(config, keys[:-1]),
                    **(
                        {"previous": _value_at(config, keys)}
                        if (
                            keys[0] in config
                            and (
                                len(keys) == 1
                                or isinstance(config[keys[0]], dict)
                                and keys[-1] in config[keys[0]]
                            )
                        )
                        else {}
                    ),
                )
            )
    return actions


_MANAGED = (CURSOR_APPROVAL_MODE_KEY, f"{CURSOR_SANDBOX_CONTAINER}.{CURSOR_SANDBOX_MODE_KEY}")


def _value_at(config: Dict[str, Any], keys: List[str]) -> Any:
    node: Any = config
    for key in keys:
        node = node[key]
    return node


__all__ = ["configure_cursor_unattended_posture", "plan"]
