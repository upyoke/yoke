"""Select only recorded, unchanged folder trust for one exact checkout."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from yoke_contracts import harness_folder_trust as trust
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.codex_config_posture import remove_trust_table
from yoke_contracts.codex_hook_trust_toml import CodexHookTrustStoreError, read_config
from yoke_contracts.harness_settings_revert import revert_entry
from yoke_contracts.harness_unattended_posture import (
    CODEX_PROJECTS_TABLE,
    CODEX_TRUST_LEVEL,
    CODEX_TRUST_LEVEL_KEY,
)
from yoke_contracts.skill_agents_ownership import replaced_by_user

_MISSING = object()
_LEFT_ALONE = "left your setting in place:"


def revert_folder_trust(
    checkout: Path,
    *,
    exclusive_reason: str = "",
    lanes_dir: Path | None = None,
    check: bool = False,
    retiring: tuple[Path, ...] = (),
) -> list[dict]:
    """Consume successful exact-entry reverts; retain unresolved ownership evidence.

    Entries owned by the checkout or by a lane under ``lanes_dir`` are selected.
    Shared approval posture
    and whole user configuration files are never selected. Older created-file
    records lack content identity and cannot authorize removal. Trust the
    ledger does not record is not Yoke's, so it is neither changed nor reported.

    *check* returns the same rows from reads alone: it takes no ledger lock
    and changes no harness file or ledger entry. The lane-path cleanup that
    runs first retires every lane that is missing or in *retiring*, so a
    check reads those lanes' entries as already gone.
    """
    root = str(checkout.resolve())
    lanes = lanes_dir.expanduser().resolve() if lanes_dir is not None else None
    gone = {path.expanduser().resolve() for path in retiring}
    results = []
    try:
        with _ledger_entries(check) as entries:
            for entry in list(entries):
                scope = _scope(entry)
                if scope is None:
                    continue
                owner, family = scope
                owner_path = Path(owner).expanduser().resolve()
                if owner_path != checkout.resolve() and not (
                    lanes is not None and owner_path.is_relative_to(lanes)
                ):
                    continue
                if exclusive_reason:
                    results.append(_result(family, "preserved", exclusive_reason, root))
                    continue
                retired = check and owner_path != checkout.resolve() and (
                    owner_path in gone or not owner_path.exists()
                )
                if retired and family == "cursor":
                    continue  # Its trust file is deleted, so the run never sees it.
                try:
                    if entry["kind"] == "created_file" and Path(entry["file"]).exists():
                        target = Path(entry["file"])
                        if (
                            not entry.get("sha256")
                            or hashlib.sha256(target.read_bytes()).hexdigest()
                            != entry["sha256"]
                        ):
                            results.append(
                                _result(
                                    family,
                                    "preserved",
                                    "trust_modified_or_unproven",
                                    root,
                                )
                            )
                            continue
                    if retired:
                        line = ""
                    elif check:
                        line = _planned_revert(entry)
                    else:
                        line = revert_entry(entry)
                    if line.startswith(_LEFT_ALONE):
                        results.append(
                            _result(family, "preserved", "trust_modified", root)
                        )
                    else:
                        entries.remove(entry)
                        if not check:
                            _drop_created_folder(entries, entry)
                        results.append(
                            _result(
                                family,
                                "removed" if line else "absent",
                                "owned_exact_entry",
                                root,
                            )
                        )
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    results.append(
                        _result(family, "failed", "trust_unreadable", root, str(exc))
                    )
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        results.append(
            _result("ledger", "failed", "trust_ledger_unreadable", root, str(exc))
        )
    return results


@contextmanager
def _ledger_entries(check: bool) -> Iterator[list]:
    """The ledger under its mutation lock, or a read-only copy for a check."""
    if check:
        yield ledger.read()
        return
    with ledger.mutation() as entries:
        yield entries


def _planned_revert(entry: dict) -> str:
    """What ``revert_entry`` would report for one folder-trust entry, read only.

    Only the three folder-trust kinds ``_scope`` selects reach here. An empty
    line means nothing to revert; a ``left your setting in place:`` line means
    the value changed after Yoke wrote it; any other line means a revert.
    """
    kind = entry["kind"]
    target = Path(entry["file"])
    if kind == "created_file":
        if replaced_by_user(target):
            return f"kept {target}: it no longer holds what Yoke installed"
        return f"removed {target}" if target.is_file() else ""
    if not target.is_file():
        return ""
    if kind == "json":
        return _planned_json(target, entry)
    if kind == "codex_trust":
        return _planned_codex_trust(target, entry["trust_key"])
    raise ValueError(f"unknown recorded folder trust kind {kind!r}")


def _planned_json(target: Path, entry: dict) -> str:
    keys = list(entry["keys"])
    node: Any = json.loads(target.read_text(encoding="utf-8"))
    for key in keys[:-1]:
        if not isinstance(node, dict) or not isinstance(node.get(key), dict):
            return ""
        node = node[key]
    current = node.get(keys[-1], _MISSING) if isinstance(node, dict) else _MISSING
    previous = entry.get("previous", _MISSING)
    if current is _MISSING or (
        previous is not _MISSING and type(current) is type(previous) and current == previous
    ):
        return ""
    owned = (entry["value"], *tuple(entry.get("derived", ())))
    if not any(type(current) is type(own) and current == own for own in owned):
        return f"{_LEFT_ALONE} {'.'.join(keys)} = {current!r} in {target}"
    return f"{'removed' if previous is _MISSING else 'restored'} {'.'.join(keys)} in {target}"


def _planned_codex_trust(target: Path, trust_key: str) -> str:
    try:
        text, document = read_config(target.resolve(strict=False))
    except CodexHookTrustStoreError as exc:
        raise ValueError(str(exc)) from exc
    table = (document.get(CODEX_PROJECTS_TABLE) or {}).get(trust_key)
    if not isinstance(table, dict) or CODEX_TRUST_LEVEL_KEY not in table:
        return ""
    dotted = f"{CODEX_PROJECTS_TABLE}[{trust_key}]"
    if (
        table != {CODEX_TRUST_LEVEL_KEY: CODEX_TRUST_LEVEL}
        or remove_trust_table(text, trust_key) is None
    ):
        return f"{_LEFT_ALONE} {dotted} = {table!r} in {target}"
    return f"removed {dotted} from {target}"


def _drop_created_folder(entries: list, entry: dict) -> None:
    """Remove the per-workspace folder Yoke made for a Cursor trust file, once empty."""
    if entry["kind"] != "created_file":
        return
    folder = ledger.created_parent_dir_entry(Path(entry["file"]).parent)
    if folder in entries and not revert_entry(folder).startswith("kept "):
        entries.remove(folder)


def _scope(entry: dict) -> tuple[str, str] | None:
    kind = entry.get("kind")
    if kind == "codex_trust" and isinstance(entry.get("trust_key"), str):
        return entry["trust_key"], "codex"
    keys = entry.get("keys")
    if (
        kind == "json"
        and isinstance(keys, list)
        and len(keys) == 3
        and keys[0] == trust.CLAUDE_PROJECTS_KEY
        and keys[2] == trust.CLAUDE_TRUST_KEY
    ):
        return keys[1], "claude-code"
    if kind == "created_file":
        target = Path(entry.get("file", ""))
        if target.name != trust.CURSOR_TRUST_FILENAME:
            return None
        # Missing old files need no mutation; their path alone cannot prove a scope.
        if target.is_file():
            payload = json.loads(target.read_text(encoding="utf-8"))
            owner = payload.get("workspacePath") if isinstance(payload, dict) else None
            if isinstance(owner, str):
                return owner, "cursor"
    return None


def _result(
    family: str, status: str, reason: str, checkout: str, detail: str = ""
) -> dict:
    return {
        "harness": family,
        "status": status,
        "reason": reason,
        "checkout": checkout,
        "detail": detail,
        "recovery": (
            "This entry changed after Yoke wrote it, so it stays; edit or remove it in the named harness configuration if you no longer want it."
            if reason.startswith("trust_modified")
            else "Repair the named harness configuration or resolve the named sharing issue, then rerun project uninstall. Never use machine uninstall to resolve project cleanup."
        ),
    }
