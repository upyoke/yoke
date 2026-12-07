"""The record of every harness setting Yoke writes outside a project.

Approval posture and folder trust live in each harness's own user-level
config, beside settings the operator owns. A value Yoke wrote and the same
value the operator chose look identical there, so ``yoke uninstall`` reverts
only what this record says Yoke wrote, and only while the harness still holds
exactly that value (:mod:`yoke_contracts.harness_settings_revert`).

The record lives in the machine home, which uninstall deletes last, after the
revert. Each entry is one of:

- ``{"kind": "json", "file", "keys", "value", "existing_depth"}`` — a JSON
  leaf at ``keys``; optional ``previous`` restores the replaced value, and
  optional ``derived`` lists values the harness itself substitutes for
  ``value`` (revert treats them as Yoke's write). A leaf the harness writes
  only because of Yoke's write is recorded the same way, as absent before;
- ``{"kind": "json_container", "file", "keys"}`` — an object Yoke created
  at ``keys`` (``[]``: the whole file); revert removes it only while empty,
  after every other entry;
- ``{"kind": "json_list_item", "file", "keys", "value", "existing_depth"}``
  — one string Yoke appended to the JSON list at ``keys``; ``existing_depth``
  counts the containers on that path, the list included, that predate it;
- ``{"kind": "codex_key", "file", "key", "value"}`` — a top-level Codex key;
  optional ``previous`` holds its original assignment text for restoration;
- ``{"kind": "codex_trust", "file", "trust_key"}`` — a Codex trust table;
- ``{"kind": "created_file", "file"}`` — a file Yoke created whole;
- ``{"kind": "created_dir", "file"}`` — a folder or symlink Yoke created whole;
- ``{"kind": "created_parent_dir", "file"}`` — a folder Yoke created only to
  hold one of its own entries; uninstall removes it only while it is empty.
  Installs record it after the entry it holds, so revert empties it first.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from yoke_contracts import platform_file_lock
from yoke_contracts.filesystem_safety import atomic_replace_bytes, retry_sharing_violations
from yoke_contracts.machine_config.runtime import yoke_home
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_contracts.skill_agents_ownership import replaced_by_user

_MISSING = object()

LEDGER_NAME = "harness-settings-written.json"
INSTALL_FAILED = "harness_file_install_failed"
CLEANUP_FAILED = "retired_agent_cleanup_failed"
SAVE_FAILED = "harness_file_record_failed"
RETRY_INSTALL = "run `yoke doctor run --only harness-setup --fix` to retry"
_IDENTITY = ("kind", "file", "keys", "key")
# Entries of the ledger hold a recorded_write is inside; record() joins it.
_HELD: ContextVar[Optional[List[Dict[str, Any]]]] = ContextVar("ledger_held", default=None)


def ledger_path() -> Path:
    return yoke_home() / LEDGER_NAME


def read() -> List[Dict[str, Any]]:
    """Recorded entries; raises ``ValueError`` when the record is unreadable."""
    path = ledger_path()
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(isinstance(e, dict) for e in payload):
        raise ValueError(f"{path} is not a list of entries")
    return payload


def record(entry: Mapping[str, Any]) -> Optional[str]:
    """Add *entry* once; return a ``SAVE_FAILED`` line when it was not recorded.

    Inside :func:`recorded_write` the entry joins that held ledger. Otherwise the
    write already happened; the line fails Setup's row, since uninstall can't revert it.
    """
    held = _HELD.get()
    if held is not None:
        _add(held, entry)
        return None
    try:
        with mutation() as entries:
            _add(entries, entry)
    except (OSError, ValueError) as exc:
        return compose_refusal(
            f"{SAVE_FAILED}: not recorded in {ledger_path()} ({exc}); yoke uninstall "
            f"will not revert this setting in {entry.get('file')}.",
            recovery=RETRY_INSTALL,
        )
    return None


def _add(entries: List[Dict[str, Any]], entry: Mapping[str, Any]) -> None:
    entry = dict(entry)
    if "previous" in entry:
        same = [old for old in entries if all(old.get(k) == entry.get(k) for k in _IDENTITY)]
        if same and _displaced_own_write(entry):
            entry = _keep_original_state(entry, same[0])
        entries[:] = [old for old in entries if old not in same]
    if entry not in entries:
        entries.append(entry)


def recorded_write(label: str, target: Path, write: Callable[[], List[str]]) -> List[str]:
    """Check, write and record one harness setting under the ledger lock.

    *write* runs holding the lock; its :func:`record` calls join the hold. A busy
    or unreadable ledger refuses before writing; a failed save names the setting.
    """
    phase = "lock"
    try:
        with mutation() as entries:
            phase, token = "write", _HELD.set(entries)
            try:
                lines = write()
            finally:
                _HELD.reset(token)
            phase = "save"
            return lines
    except (OSError, ValueError) as exc:
        if phase == "lock":
            note = f"record lock busy: {exc}" if isinstance(exc, BlockingIOError) else str(exc)
            reason = f"{INSTALL_FAILED}: {target} was not changed ({note})."
        elif phase == "write":
            reason = f"{INSTALL_FAILED}: {target} could not be updated ({exc})."
        else:
            reason = f"{SAVE_FAILED}: {target} was changed but not recorded in {ledger_path()} ({exc}); yoke uninstall will not revert it."
        return [f"{label}: {compose_refusal(reason, recovery=RETRY_INSTALL)}"]


def adopt(entry: Mapping[str, Any]) -> bool:
    """Inside :func:`recorded_write`, record a value already set but never recorded."""
    held = _HELD.get()
    if held is None or any(all(old.get(k) == entry.get(k) for k in _IDENTITY) for old in held):
        return False
    held.append(dict(entry))
    return True


def _displaced_own_write(entry: Mapping[str, Any]) -> bool:
    """A rewrite replaced Yoke's value or the harness's substitute for it."""
    return entry["previous"] in (entry.get("value"), *entry.get("derived", ()))


def _keep_original_state(entry: Dict[str, Any], original: Mapping[str, Any]):
    """Keep what the first write found: that is the state before Yoke."""
    kept = {k: v for k, v in entry.items() if k != "previous"}
    if "previous" in original:
        kept["previous"] = original["previous"]
    if "existing_depth" in original:
        kept["existing_depth"] = original["existing_depth"]
    return kept


def json_entry(
    file: Path,
    keys: List[str],
    value: Any,
    *,
    existing_depth: int,
    previous: Any = _MISSING,
    derived: tuple = (),
) -> Dict[str, Any]:
    """A JSON leaf; ``existing_depth`` containers on its path predate the write.

    Revert drops the containers Yoke created once they are empty, and never
    the ones the operator already had.
    """
    return {
        "kind": "json",
        "file": str(file),
        "keys": list(keys),
        "value": value,
        "existing_depth": existing_depth,
        **({"previous": previous} if previous is not _MISSING else {}),
        **({"derived": list(derived)} if derived else {}),
    }


def json_container_entry(file: Path, keys: List[str]) -> Dict[str, Any]:
    return {"kind": "json_container", "file": str(file), "keys": list(keys)}


def existing_depth(payload: Any, containers: List[str]) -> int:
    """How many of *containers*, walked from *payload*, already exist."""
    depth = 0
    node = payload
    for key in containers:
        if not isinstance(node, dict) or not isinstance(node.get(key), dict):
            break
        node = node[key]
        depth += 1
    return depth


def codex_key_entry(
    file: Path, key: str, value: str, *, previous: Any = _MISSING
) -> Dict[str, Any]:
    return {
        "kind": "codex_key",
        "file": str(file),
        "key": key,
        "value": value,
        **({"previous": previous} if previous is not _MISSING else {}),
    }


def codex_trust_entry(file: Path, trust_key: str) -> Dict[str, Any]:
    return {"kind": "codex_trust", "file": str(file), "trust_key": trust_key}


def created_file_entry(file: Path) -> Dict[str, Any]:
    return {"kind": "created_file", "file": str(file)}


def created_dir_entry(path: Path) -> Dict[str, Any]:
    return {"kind": "created_dir", "file": str(path)}


def created_parent_dir_entry(path: Path) -> Dict[str, Any]:
    return {"kind": "created_parent_dir", "file": str(path)}


@contextmanager
def mutation():
    """Serialize ledger read, selective consumption and atomic replacement."""
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(".lock").open("a", encoding="utf-8", newline="\n") as lock:
        platform_file_lock.acquire_exclusive_nonblocking(lock.fileno())
        entries = read()
        before = deepcopy(entries)
        yield entries
        if entries != before:
            tmp = path.with_suffix(path.suffix + ".yoke-tmp")
            tmp.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8", newline="\n")
            retry_sharing_violations(lambda: os.replace(tmp, path))


class UnownedPath(Exception):
    """The path already exists and this installer has no authority to change it."""


class InstallPathError(OSError):
    def __init__(self, reason: str, detail: str, recovery: str = RETRY_INSTALL):
        self.reason = reason
        super().__init__(compose_refusal(f"{reason}: {detail}", recovery=recovery))


def _create_file(path: Path, data: bytes, created: list[Path]) -> None:
    with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o644)) as stream:
        created.append(path)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def install_path(
    path: Path,
    content: bytes | Mapping[str, bytes],
    current: Callable[[], bool],
    *,
    update_folder: Callable[[], bool | None] | None = None,
    take_over: Callable[[Path], None] | None = None,
) -> bool:
    """Check, write and record one path under the nonwaiting ledger lock.

    Returns false when *current* already holds. A folder updater returns true
    after an in-place update or false after removing the old folder. With
    *take_over* the path is always Yoke's: a matching copy is recorded, and
    anything else is handed to *take_over* to move aside before writing.
    """
    entry = created_file_entry(path) if isinstance(content, bytes) else created_dir_entry(path)
    if current() and (take_over is None or entry in read()):
        return False
    pending: list[dict] = []
    created: list[Path] = []
    try:
        with mutation() as entries:
            if current():
                if take_over is not None and entry not in entries:
                    entries.append(entry)
                return False
            if os.path.lexists(path) and (entry not in entries or replaced_by_user(path)):
                if take_over is None:
                    raise UnownedPath(path)
                take_over(path)
            elif os.path.lexists(path):
                if isinstance(content, bytes):
                    atomic_replace_bytes(path, content)
                    return True
                if update_folder is not None and update_folder():
                    return True
            parents = []
            for parent in path.parents:
                if os.path.lexists(parent):
                    break
                parents.append(parent)
            for parent in reversed(parents):
                parent.mkdir()
            if isinstance(content, bytes):
                _create_file(path, content, created)
            else:
                path.mkdir()
                created.append(path)
                for name, data in content.items():
                    child = path / name
                    child.parent.mkdir(parents=True, exist_ok=True)
                    _create_file(child, data, created)
            pending = [item for item in (entry, *map(created_parent_dir_entry, parents))
                       if item not in entries]
            entries.extend(pending)
    except (OSError, ValueError) as exc:
        if created and entry not in entries:
            pending = [entry]
        note = f"record lock busy: {exc}" if isinstance(exc, BlockingIOError) else str(exc)
        detail = f"could not install {path} or save its record in {ledger_path()} ({note})"
        recovery = RETRY_INSTALL
        if entry in pending and created:
            recovery = f"move {path} aside, then {RETRY_INSTALL}"
        if pending:
            detail += ". " + ". ".join(f"{item['file']} left without a record" for item in pending)
            recovery = f"fix the reported error, then {recovery}"
        reason = SAVE_FAILED if pending else INSTALL_FAILED
        raise InstallPathError(reason, detail, recovery) from exc
    return True


__all__ = [
    "LEDGER_NAME",
    "codex_key_entry",
    "codex_trust_entry",
    "created_dir_entry",
    "created_file_entry",
    "created_parent_dir_entry",
    "existing_depth",
    "json_container_entry",
    "json_entry",
    "adopt",
    "ledger_path",
    "mutation",
    "read",
    "record",
    "recorded_write",
]
