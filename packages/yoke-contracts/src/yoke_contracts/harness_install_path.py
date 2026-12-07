"""Check, write and record one harness file or folder under the ledger lock.

The shared installer for Yoke's named agents, skill folders and the Claude
rules file. Each path is checked, written and recorded in one hold of the
harness settings ledger lock (:mod:`yoke_contracts.harness_settings_ledger`);
a busy lock writes nothing. Each ``created_file``/``created_dir`` record keeps
the SHA-256 of what Yoke wrote, so a later install updates Yoke's own copy in
place but backs up a copy a person changed (``take_over``).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.filesystem_safety import atomic_replace_bytes
from yoke_contracts.platform_links import is_link
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_contracts.skill_agents_ownership import replaced_by_user


class UnownedPath(Exception):
    """The path already exists and this installer has no authority to change it."""


class InstallPathError(OSError):
    def __init__(self, reason: str, detail: str, recovery: str = ledger.RETRY_INSTALL):
        self.reason = reason
        super().__init__(compose_refusal(f"{reason}: {detail}", recovery=recovery))


def content_digest(content: bytes | Mapping[str, bytes]) -> str:
    """SHA-256 of a file's bytes, or of a folder's relative paths and file bytes."""
    if isinstance(content, bytes):
        return hashlib.sha256(content).hexdigest()
    digest = hashlib.sha256()
    for name in sorted(content):
        digest.update(name.encode("utf-8") + b"\0" + hashlib.sha256(content[name]).digest())
    return digest.hexdigest()


def disk_digest(path: Path, folder: bool) -> Optional[str]:
    """What :func:`content_digest` gives for *path* as it is now.

    ``None`` when it is unreadable or holds a link, which Yoke never writes.
    """
    try:
        if is_link(path):
            return None
        if not folder:
            return content_digest(path.read_bytes())
        children = list(path.rglob("*"))
        if any(is_link(child) for child in children):
            return None
        return content_digest({p.relative_to(path).as_posix(): p.read_bytes() for p in children if p.is_file()})
    except OSError:
        return None


def edited_since_written(entry: Mapping[str, Any]) -> bool:
    """Whether a hashed ``created_file``/``created_dir`` path no longer holds what Yoke wrote.

    An unreadable path counts as edited, so it is kept; a missing one does not.
    """
    target = Path(str(entry.get("file")))
    if "sha256" not in entry or not os.path.lexists(target):
        return False
    return disk_digest(target, entry.get("kind") == "created_dir") != entry["sha256"]


def recorded_entry(entries: List[Dict[str, Any]], entry: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The recorded entry for *entry*'s kind and path, whatever hash it carries."""
    return next((e for e in entries if e.get("kind") == entry["kind"] and e.get("file") == entry["file"]), None)


def is_recorded(entry: Mapping[str, Any]) -> bool:
    return recorded_entry(ledger.read(), entry) is not None


def _record(entries: List[Dict[str, Any]], entry: Dict[str, Any]) -> None:
    """Record *entry*, replacing an older record of the same path where it stood."""
    old = recorded_entry(entries, entry)
    if old is None:
        entries.append(entry)
    else:
        entries[entries.index(old)] = entry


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
    *take_over* the path is always Yoke's: a matching copy is recorded, Yoke's
    unchanged copy (its recorded hash still matches) is updated in place, and
    anything else is handed to *take_over* to move aside before writing.
    """
    folder = not isinstance(content, bytes)
    base = ledger.created_dir_entry(path) if folder else ledger.created_file_entry(path)
    entry = {**base, "sha256": content_digest(content)}
    if current() and (take_over is None or (recorded_entry(ledger.read(), entry) or {}).get("sha256") == entry["sha256"]):
        return False
    pending: list[dict] = []
    created: list[Path] = []
    try:
        with ledger.mutation() as entries:
            recorded = recorded_entry(entries, entry)
            if current():
                if take_over is not None or recorded is not None:
                    _record(entries, entry)
                return False
            if os.path.lexists(path):
                ours = recorded is not None and not replaced_by_user(path) and (
                    take_over is None or recorded.get("sha256") == disk_digest(path, folder)
                )
                if not ours:
                    if take_over is None:
                        raise UnownedPath(path)
                    take_over(path)
                elif not folder:
                    atomic_replace_bytes(path, content)
                    _record(entries, entry)
                    return True
                elif update_folder is not None and update_folder():
                    _record(entries, entry)
                    return True
            parents = []
            for parent in path.parents:
                if os.path.lexists(parent):
                    break
                parents.append(parent)
            for parent in reversed(parents):
                parent.mkdir()
            if folder:
                path.mkdir()
                created.append(path)
                for name, data in content.items():
                    child = path / name
                    child.parent.mkdir(parents=True, exist_ok=True)
                    _create_file(child, data, created)
            else:
                _create_file(path, content, created)
            pending = [item for item in (entry, *map(ledger.created_parent_dir_entry, parents))
                       if recorded_entry(entries, item) is None]
            _record(entries, entry)
            entries.extend(item for item in pending if item is not entry)
    except (OSError, ValueError) as exc:
        if created and recorded_entry(entries, entry) is None:
            pending = [entry]
        note = f"record lock busy: {exc}" if isinstance(exc, BlockingIOError) else str(exc)
        detail = f"could not install {path} or save its record in {ledger.ledger_path()} ({note})"
        recovery = ledger.RETRY_INSTALL
        if entry in pending and created and take_over is None:
            recovery = f"move {path} aside, then {ledger.RETRY_INSTALL}"
        if pending:
            detail += ". " + ". ".join(f"{item['file']} left without a record" for item in pending)
            recovery = f"fix the reported error, then {recovery}"
        reason = ledger.SAVE_FAILED if pending else ledger.INSTALL_FAILED
        raise InstallPathError(reason, detail, recovery) from exc
    return True


__all__ = [
    "InstallPathError",
    "UnownedPath",
    "content_digest",
    "disk_digest",
    "edited_since_written",
    "install_path",
    "is_recorded",
    "recorded_entry",
]
