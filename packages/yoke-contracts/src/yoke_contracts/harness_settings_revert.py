"""Undo the harness settings :mod:`harness_settings_ledger` says Yoke wrote.

A setting is reverted only while the harness still holds exactly the value
Yoke wrote; a value the operator has since changed is reported and left
alone, and one that is already gone needs nothing. Run twice, it is a no-op.
"""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from pathlib import Path
from typing import Any, Dict, List, Tuple

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.filesystem_safety import atomic_replace_bytes
from yoke_contracts.harness_install_path import edited_since_written
from yoke_contracts.owner_private_path import write_owner_private
from yoke_contracts.platform_links import is_link, remove_link
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_contracts.skill_agents_ownership import replaced_by_user
from yoke_contracts.codex_config_posture import (
    remove_top_level_key,
    replace_top_level_assignment,
    top_level_assignment,
    remove_trust_table,
)
from yoke_contracts.codex_hook_trust_toml import (
    CodexHookTrustStoreError,
    mutate,
    read_config,
)
from yoke_contracts.harness_unattended_posture import (
    CODEX_PROJECTS_TABLE,
    CODEX_TRUST_LEVEL,
    CODEX_TRUST_LEVEL_KEY,
    cursor_config_path,
)

_MISSING = object()


def revert_recorded() -> Tuple[List[str], List[str]]:
    """Revert every recorded setting; return (report lines, failures)."""
    try:
        entries = ledger.read()
    except (OSError, ValueError) as exc:
        return [], [f"{ledger.ledger_path()} could not be read ({exc})"]
    lines: List[str] = []
    failures: List[str] = []
    # Containers and created folders go last, deepest first, once the
    # entries they held are gone.
    containers = [e for e in entries if e.get("kind") == "json_container"]
    containers.sort(key=lambda e: -len(e.get("keys") or ()))
    folders = [e for e in entries if e.get("kind") == "created_parent_dir"]
    folders.sort(key=lambda e: -len(Path(str(e.get("file"))).parts))
    leaves = [e for e in entries if e not in containers and e not in folders]
    for entry in [*leaves, *containers, *folders]:
        try:
            line = revert_entry(entry)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{entry.get('file')}: {type(exc).__name__}: {exc}")
        else:
            if line:
                lines.append(line)
    return lines, failures


def revert_entry(entry: Dict[str, Any], *, check: bool = False) -> str:
    """Revert one already-selected owned entry; report changes or preservation.

    *check* returns the same line from plain reads and writes nothing: no
    file changes, no Codex config lock.
    """
    kind = entry["kind"]
    target = Path(entry["file"])
    if kind in ("created_file", "created_dir") and replaced_by_user(target):
        return f"kept {target}: it no longer holds what Yoke installed"
    if kind in ("created_file", "created_dir") and edited_since_written(entry):
        return f"kept {target}: it was changed after Yoke wrote it"
    if kind == "created_file":
        if not target.is_file():
            return ""
        if not check:
            target.unlink()
        return f"removed {target}"
    if kind == "created_dir":
        return _revert_created_dir(target, check)
    if kind == "created_parent_dir":
        return _revert_parent_dir(target, check)
    if not target.is_file():
        return ""
    if kind == "json":
        return _revert_json(
            target,
            list(entry["keys"]),
            entry["value"],
            int(entry["existing_depth"]),
            entry.get("previous", _MISSING),
            tuple(entry.get("derived", ())),
            check=check,
        )
    if kind == "json_container":
        return _revert_json_container(target, list(entry["keys"]), check)
    if kind == "json_list_item":
        return _revert_json_list_item(
            target,
            list(entry["keys"]),
            entry["value"],
            int(entry["existing_depth"]),
            check,
        )
    if kind == "codex_key":
        return _revert_codex_key(
            target, entry["key"], entry["value"], entry.get("previous", _MISSING), check
        )
    if kind == "codex_trust":
        return _revert_codex_trust(target, entry["trust_key"], check)
    raise ValueError(f"unknown recorded setting kind {kind!r}")


def _revert_created_dir(target: Path, check: bool = False) -> str:
    # A Windows junction is a link too: remove it without following it.
    if is_link(target):
        if not check:
            remove_link(target)
    elif target.is_dir():
        if not check:
            shutil.rmtree(target)
    else:
        return ""
    return f"removed {target}"


def _revert_parent_dir(target: Path, check: bool = False) -> str:
    """Remove a folder Yoke made to hold its entries, but only once empty."""
    if target.is_symlink() or not target.is_dir():
        return ""
    if any(target.iterdir()):
        return f"kept {target}: it holds files Yoke did not put there"
    if not check:
        target.rmdir()
    return f"removed empty {target}"


def _revert_json(
    target: Path,
    keys: List[str],
    value: Any,
    existing: int,
    previous: Any = _MISSING,
    derived: tuple = (),
    *,
    check: bool = False,
) -> str:
    payload = json.loads(target.read_text(encoding="utf-8"))
    dotted = ".".join(keys)
    parents: List[Dict[str, Any]] = []
    node: Any = payload
    for key in keys[:-1]:
        if not isinstance(node, dict) or not isinstance(node.get(key), dict):
            return ""
        parents.append(node)
        node = node[key]
    current = node.get(keys[-1], _MISSING) if isinstance(node, dict) else _MISSING
    if current is _MISSING:
        return ""
    if (
        previous is not _MISSING
        and type(current) is type(previous)
        and current == previous
    ):
        return ""
    if not any(
        type(current) is type(own) and current == own for own in (value, *derived)
    ):
        return _left_alone(target, dotted, current)
    if previous is _MISSING:
        del node[keys[-1]]
    else:
        node[keys[-1]] = previous
    # Drop emptied containers Yoke created; keep every one that predated it.
    for depth in range(len(parents) - 1, existing - 1, -1):
        if parents[depth][keys[depth]]:
            break
        del parents[depth][keys[depth]]
    if not check:
        _replace(target, json.dumps(payload, indent=2) + "\n")
    return f"{'removed' if previous is _MISSING else 'restored'} {dotted} in {target}"


def _revert_json_container(target: Path, keys: List[str], check: bool = False) -> str:
    """Remove an object Yoke created, or the file at ``[]``, once empty."""
    payload = json.loads(target.read_text(encoding="utf-8"))
    if not keys:
        if payload != {}:
            return ""
        if not check:
            target.unlink()
        return f"removed empty {target}"
    node: Any = payload
    for key in keys[:-1]:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict) or node.get(keys[-1], _MISSING) != {}:
        return ""
    del node[keys[-1]]
    if not check:
        _replace(target, json.dumps(payload, indent=2) + "\n")
    return f"removed empty {'.'.join(keys)} in {target}"


def _revert_json_list_item(
    target: Path, keys: List[str], value: Any, existing: int, check: bool = False
) -> str:
    """Remove the one appended value; drop the containers Yoke created."""
    payload = json.loads(target.read_text(encoding="utf-8"))
    path: List[Any] = [payload]
    for key in keys:
        node = path[-1]
        child = node.get(key) if isinstance(node, dict) else None
        if not isinstance(child, (dict, list)):
            return ""
        path.append(child)
    items = path[-1]
    if not isinstance(items, list) or value not in items:
        return ""
    items.remove(value)
    # path[d + 1] is the container at keys[d]; keep every one that predated.
    for depth in range(len(keys) - 1, existing - 1, -1):
        if path[depth + 1]:
            break
        del path[depth][keys[depth]]
    if not check:
        _replace(target, json.dumps(payload, indent=2) + "\n")
    return f"removed {value!r} from {'.'.join(keys)} in {target}"


def _revert_codex_key(
    target: Path, key: str, value: str, previous: Any = _MISSING, check: bool = False
) -> str:
    def plan(text, document):
        current = document.get(key, _MISSING)
        if current is _MISSING:
            return text, ""
        if previous is not _MISSING and top_level_assignment(text, key) == previous:
            return text, ""
        if current != value:
            return text, _left_alone(target, key, current)
        updated = remove_top_level_key(text, key)
        if updated is None:
            return text, _left_alone(target, key, current)
        if previous is not _MISSING:
            updated = replace_top_level_assignment(text, key, previous)
        return (
            updated,
            f"{'removed' if previous is _MISSING else 'restored'} {key} in {target}",
        )

    return _mutate_codex(target, plan, check)


def _revert_codex_trust(target: Path, trust_key: str, check: bool = False) -> str:
    def plan(text, document):
        table = (document.get(CODEX_PROJECTS_TABLE) or {}).get(trust_key)
        if not isinstance(table, dict) or CODEX_TRUST_LEVEL_KEY not in table:
            return text, ""
        dotted = f"{CODEX_PROJECTS_TABLE}[{trust_key}]"
        if table != {CODEX_TRUST_LEVEL_KEY: CODEX_TRUST_LEVEL}:
            return text, _left_alone(target, dotted, table)
        updated = remove_trust_table(text, trust_key)
        if updated is None:
            return text, _left_alone(target, dotted, table)
        return updated, f"removed {dotted} from {target}"

    return _mutate_codex(target, plan, check)


def _mutate_codex(target, planner, check: bool = False):
    """Apply *planner* under the config lock, or, for *check*, plan it from a plain read."""
    try:
        if not check:
            return mutate(target, planner)
        path = Path(target).resolve(strict=False)
        text, document = read_config(path)
        updated, result = planner(text, document)
        if updated != text:
            # The same validation the write performs before it publishes.
            try:
                tomllib.loads(updated)
            except ValueError as exc:
                raise CodexHookTrustStoreError(
                    compose_refusal(
                        f"refusing invalid Codex config update for {path}.",
                        recovery="keep the original file and report the writer failure.",
                    )
                ) from exc
        return result
    except CodexHookTrustStoreError as exc:
        raise ValueError(str(exc)) from exc


def _left_alone(target: Path, dotted: str, current: Any) -> str:
    return f"left your setting in place: {dotted} = {current!r} in {target}"


def _replace(target: Path, text: str) -> None:
    # Cursor's cli-config.json holds its auth cache: revert it through the
    # owner-private writer, as the posture install writes it. Other settings
    # files keep their own mode and Windows access list.
    if _is_cursor_config(target):
        write_owner_private(target, text)
        return
    atomic_replace_bytes(target, text.encode("utf-8"))


def _is_cursor_config(target: Path) -> bool:
    # The canonical path decides first, so an alias inspection that fails
    # cannot send Cursor's auth cache to the generic writer.
    canonical = cursor_config_path()
    if _normalized(target) == _normalized(canonical):
        return True
    try:
        return os.path.samefile(target, canonical)
    except OSError:
        return False


def _normalized(path: Path) -> str:
    return os.path.normcase(os.path.abspath(path))


__all__ = ["revert_recorded", "revert_entry"]
