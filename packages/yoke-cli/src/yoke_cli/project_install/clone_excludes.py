"""Git clone-local ignore entries and the install ownership they carry.

Every file the install creates in the checkout stays untracked, and an entry
here keeps it out of ``git status``. The manifest records the entries the
install added, so a rerun retires the ones it no longer needs and uninstall
removes exactly those, restoring the file's prior bytes; a line the operator
wrote is never recorded.
"""

from __future__ import annotations

import re
import stat
from collections.abc import Callable
from pathlib import Path

from yoke_cli.project_install import checkout_gate
from yoke_contracts.filesystem_safety import atomic_replace_bytes
from yoke_contracts.machine_config.checkout import LANES_DIR
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.refusal_recovery import compose_refusal

KEY = "clone_excludes"
# The whole ``.yoke/`` tree: seeded settings, rendered views, the recovery
# record and runtime state. A team that shares one of these files tracks it
# (``git add -f``), and Git keeps a tracked path visible despite the exclude.
YOKE_TREE_ENTRY = "/.yoke/"
ENTRIES = (YOKE_TREE_ENTRY, f"/{LANES_DIR}/", "/.claude/settings.local.json")
# Anchored, literal paths only: no pattern syntax, comments or negation.
_ENTRY = re.compile(r"/(?:[^\s*?\[\]\\!#/][^\s*?\[\]\\/]*/?)+")


def entry_for(rel: str) -> str:
    """The anchored exclude line for one repo-relative path or tree."""
    entry = "/" + rel.replace("\\", "/").strip("/")
    if not _ENTRY.fullmatch(entry):
        raise ProjectInstallError(
            compose_refusal(
                f"clone_exclude_path_unsupported: {rel!r} cannot be written as a literal Git exclude line.",
                recovery="Rename the path without spaces or pattern characters, then rerun yoke project install.",
            )
        )
    return entry


def validate_entries(value: object, *, source: str) -> None:
    if (
        not isinstance(value, list)
        or any(not isinstance(entry, str) or not _ENTRY.fullmatch(entry) for entry in value)
        or len(value) != len(set(value))
    ):
        raise ProjectInstallError(f"{source} {KEY} must list unique anchored Yoke clone excludes")


def _refusal(path: Path, reason: object) -> ProjectInstallError:
    return ProjectInstallError(
        compose_refusal(
            f"clone_exclude_unwritable: {path}: {reason}",
            recovery="Repair Git metadata or permissions, then rerun yoke project install.",
        )
    )


def _path(root: Path) -> Path:
    expected = root / ".git/info/exclude"
    try:
        result = checkout_gate.run_git(root, "rev-parse", "--git-path", "info/exclude")
    except (OSError, UnicodeError) as exc:
        raise _refusal(expected, exc) from exc
    if result.returncode or not result.stdout.strip():
        raise _refusal(expected, result.stderr.strip() or "Git returned no exclude path")
    return root / Path(result.stdout.strip())


def _read(path: Path) -> bytes:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise OSError("expected a regular Git exclude file")
        return path.read_bytes()
    except FileNotFoundError:
        return b""
    except OSError as exc:
        raise _refusal(path, exc) from exc


def _write(path: Path, data: bytes) -> None:
    try:
        if path.exists():
            # Atomic replacement alone could bypass a read-only file's mode.
            with path.open("r+b"):
                pass
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_replace_bytes(path, data)
    except OSError as exc:
        raise _refusal(path, exc) from exc


def _missing(data: bytes, entries: tuple[str, ...]) -> list[str]:
    lines = data.splitlines()
    return [entry for entry in entries if entry.encode() not in lines]


def preview(root: Path, entries: tuple[str, ...] = ENTRIES) -> list[str]:
    if not checkout_gate.is_git_checkout(root):
        return []
    return _missing(_read(_path(root)), entries)


def converge(root: Path, wanted: list[str], owned: list[str]) -> dict[str, list[str]]:
    """Add the wanted entries and retire owned ones no longer wanted.

    Returns the entries added and removed plus the new owned list: owned
    entries still wanted, then the ones this call added.
    """
    added = append(root, tuple(wanted))
    stale = [entry for entry in owned if entry not in wanted]
    removed = remove(root, stale)
    kept = [entry for entry in owned if entry in wanted]
    return {
        "added": added,
        "removed": removed,
        "owned": kept + [entry for entry in added if entry not in kept],
    }


def append(
    root: Path, entries: tuple[str, ...], *, before_write: Callable[[list[str]], None] | None = None
) -> list[str]:
    path = _path(root)
    data = _read(path)
    added = _missing(data, entries)
    if before_write is not None:
        before_write(added)
    if added:
        newline = b"\r\n" if b"\r\n" in data else b"\n"
        lines = b"".join(entry.encode() + newline for entry in added)
        # A file whose last line has no newline gets the entries in front of
        # it, so its own bytes stay an exact suffix that removal restores.
        ends_open = data and not data.endswith(b"\n")
        _write(path, lines + data if ends_open else data + lines)
    return added


def remove(root: Path, owned: list[str], *, check: bool = False) -> list[str]:
    """Drop the owned entries; *check* only proves the file is writable."""
    if not owned:
        return []
    path = _path(root)
    removed, kept = _split(_read(path), owned)
    if removed:
        if check:
            try:
                with path.open("r+b"):
                    pass
            except OSError as exc:
                raise _refusal(path, exc) from exc
        else:
            _write(path, b"".join(kept))
    return removed


def remaining(root: Path, owned: list[str]) -> list[str]:
    """The exclude lines :func:`remove` would leave, without their line ends."""
    if not checkout_gate.is_git_checkout(root):
        return []
    kept = _split(_read(_path(root)), owned)[1]
    return [line.rstrip(b"\r\n").decode("utf-8", "replace") for line in kept]


def _split(data: bytes, owned: list[str]) -> tuple[list[str], list[bytes]]:
    """The owned entries found (first occurrence each) and the lines kept."""
    pending = {entry.encode() for entry in owned}
    removed = []
    kept = []
    for line in data.splitlines(keepends=True):
        entry = line.rstrip(b"\r\n")
        if entry in pending:
            pending.remove(entry)
            removed.append(entry.decode())
        else:
            kept.append(line)
    return removed, kept
