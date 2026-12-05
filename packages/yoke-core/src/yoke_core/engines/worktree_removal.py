"""Removing a lane directory so no interruption can strand it half-deleted.

``git worktree remove`` deletes the tree file by file and drops git's admin
record last. A doctor ``--fix`` run killed by its check budget mid-removal once
left a registered worktree with thousands of tracked files gone, which every
later residue read preserved as dirty work. Removal here is three resumable
steps instead: rename the directory to a tombstone on the same filesystem (one
atomic step), remove that one now-missing registration, then delete the
tombstone. An interruption after the rename leaves only a tombstone, which
any later sweep finishes through :func:`finish_tombstones`.

Only the retired record goes, through ``git worktree remove`` on its missing
path: ``git worktree prune`` would also drop a person's own moved worktree.
Git reuses a freed record name, so the path a record holds, not a tombstone's
link alone, proves whose it is.

A removal runs to completion once started: it is not bounded by a caller's
shrinking check deadline, and its git step has its own fixed timeout. A
doctor check starts one only while enough budget remains, and otherwise
defers it to the next run with the reason named.
"""

from __future__ import annotations

import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from yoke_contracts.harness_lane_cleanup import worktree_cleanup_warning
from yoke_contracts.doctor_budget import pause_check_budget, remaining_budget
from yoke_contracts.filesystem_safety import retry_sharing_violations
from yoke_core.engines.git_worktree_registry import (
    ParsedWorktree,
    is_managed_worktree_path,
    parse_worktree_porcelain,
)

TOMBSTONE_PREFIX = ".removing-"
# git steps are bounded on their own clock, never the caller's deadline.
GIT_TIMEOUT_S = 60.0
# A doctor check starts a removal only with at least this much budget left.
REMOVAL_MIN_BUDGET_S = 10.0
MANAGED_ROOTS = (Path(".worktrees"), Path(".claude") / "worktrees")
# Windows refuses to rename a folder another program holds open: a file handle
# inside it is ERROR_SHARING_VIOLATION (32), a shell standing in it as its
# working directory is ERROR_ACCESS_DENIED (5).
IN_USE_WINERRORS = frozenset({5, 32})


@dataclass(frozen=True)
class WorktreeRemoval:
    """Whether a worktree is gone from git; ``reason`` names what remains."""

    removed: bool
    reason: str = ""
    in_use: bool = False


def removal_deferral() -> str:
    """Why a removal must wait for a later run; empty when it may start now."""
    remaining = remaining_budget()
    if remaining is None or remaining >= REMOVAL_MIN_BUDGET_S:
        return ""
    return (
        f"removal deferred: {max(remaining, 0):.0f}s of the check budget remain "
        f"and a removal runs to completion once started (needs "
        f"{REMOVAL_MIN_BUDGET_S:.0f}s); rerun with --fix to retire it"
    )


def remove_worktree(
    repo_root: str | Path, worktree_path: str | Path
) -> WorktreeRemoval:
    """Retire one proved-disposable worktree through a tombstone."""
    if not str(worktree_path).strip():
        # ``Path("")`` is the current directory: removing it would retire
        # whatever checkout the caller happens to be standing in.
        return WorktreeRemoval(
            False,
            "worktree_path_missing: no lane path was recorded, so nothing was "
            "removed; record it with `yoke item-worktrees path-record` and "
            "rerun the merge",
        )
    deferred = removal_deferral()
    if deferred:
        return WorktreeRemoval(False, deferred)
    with pause_check_budget():
        return _remove(Path(repo_root), Path(worktree_path))


def remove_stray_folder(
    repo_root: str | Path, folder: str | Path
) -> WorktreeRemoval:
    """Retire one unregistered managed folder through a tombstone.

    The caller has proved git registers no worktree there and that every path
    in it is ignored; the folder is renamed to a tombstone and then finished
    exactly like an interrupted lane removal.
    """
    deferred = removal_deferral()
    if deferred:
        return WorktreeRemoval(False, deferred)
    repo = Path(repo_root)
    path = Path(folder)
    name = f"{TOMBSTONE_PREFIX}{path.name}-{uuid.uuid4().hex[:8]}"
    tombstone = _tombstone_home(repo.resolve(), path.resolve()) / name
    with pause_check_budget():
        refused = _rename_to_tombstone(path, tombstone, "folder")
        if refused is not None:
            return refused
        [result] = _finish(repo, [tombstone])
    return result


def tombstones(repo_root: str | Path) -> list[Path]:
    """Tombstones an interrupted removal left under the managed lane roots."""
    found: list[Path] = []
    for managed in MANAGED_ROOTS:
        root = Path(repo_root) / managed
        if root.is_dir():
            found.extend(
                sorted(
                    child
                    for child in root.iterdir()
                    if child.name.startswith(TOMBSTONE_PREFIX) and child.is_dir()
                )
            )
    return found


def finish_tombstones(repo_root: str | Path) -> list[WorktreeRemoval]:
    """Complete every interrupted removal; one result per tombstone found."""
    leftovers = tombstones(repo_root)
    if not leftovers:
        return []
    with pause_check_budget():
        return _finish(Path(repo_root), leftovers)


def _tombstone_home(repo_root: Path, path: Path) -> Path:
    """The managed root holding ``path``, where the sweep looks for tombstones."""
    for managed in MANAGED_ROOTS:
        root = repo_root / managed
        if path.is_relative_to(root):
            return root
    return path.parent


def _remove(repo_root: Path, path: Path) -> WorktreeRemoval:
    admin = _admin_dir(path)
    if admin is None or not admin.is_dir():
        return WorktreeRemoval(False, f"{path} is not a worktree git registers")
    lock = admin / "locked"
    if lock.exists():
        # git refuses to remove a locked registration, so the tree stays.
        note = lock.read_text(encoding="utf-8", errors="replace").strip()
        return WorktreeRemoval(
            False, f"worktree is locked ({note or 'no reason recorded'})"
        )
    if warning := worktree_cleanup_warning(path):
        return WorktreeRemoval(False, warning)
    name = f"{TOMBSTONE_PREFIX}{path.name}-{uuid.uuid4().hex[:8]}"
    tombstone = _tombstone_home(repo_root.resolve(), path.resolve()) / name
    refused = _rename_to_tombstone(path, tombstone, "worktree")
    if refused is not None:
        return refused
    [result] = _finish(repo_root, [tombstone])
    if result.removed:
        _remove_empty_parent(path.parent)
    return result


def _rename_to_tombstone(
    path: Path, tombstone: Path, kind: str
) -> WorktreeRemoval | None:
    """Rename ``path`` aside; ``None`` once renamed, else why it stays.

    A program briefly holding the folder (an editor save, an antivirus scan)
    is outlasted by the shared sharing-violation retry; one still holding it
    afterwards is reported ``in_use`` so the caller defers cleanup.
    """
    try:
        retry_sharing_violations(lambda: path.rename(tombstone))
    except OSError as exc:
        if getattr(exc, "winerror", None) in IN_USE_WINERRORS:
            return WorktreeRemoval(
                False, f"{path} in use by another program", in_use=True
            )
        return WorktreeRemoval(False, f"{kind} rename refused for {path}: {exc}")
    return None


def _admin_dir(tree: Path) -> Path | None:
    """Git's record for a linked worktree, read from its ``.git`` link file."""
    try:
        link = (tree / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not link.startswith("gitdir: "):
        return None
    admin = Path(link.removeprefix("gitdir: "))
    return admin if admin.is_absolute() else (tree / admin).resolve()


def remove_missing_managed_records(repo_root: str | Path) -> dict[Path, str]:
    """Remove the record of each missing, unlocked worktree in a managed folder.

    Returns why each record that should have gone is still there, by path. An
    unreadable registry is reported against the checkout itself.
    """
    root = Path(repo_root).resolve()
    entries = _registry(root)
    if isinstance(entries, str):
        return {root: entries}
    kept: dict[Path, str] = {}
    for entry in entries:
        path = Path(entry.path).resolve()
        if entry.lock_reason is not None or not is_managed_worktree_path(path, root):
            continue
        if _is_missing(path) and (refused := _remove_missing_record(root, path)):
            kept[path] = refused
    return kept


def _registry(repo_root: Path) -> list[ParsedWorktree] | str:
    """Every worktree git records, or why the list could not be read."""
    listed = _git(repo_root, "worktree", "list", "--porcelain")
    if isinstance(listed, str):
        return listed
    return parse_worktree_porcelain(listed.decode("utf-8", errors="surrogateescape"))


def _is_missing(path: Path) -> bool:
    """Whether nothing is at ``path``; one that cannot be read is not missing."""
    try:
        path.lstat()
    except OSError as exc:
        return isinstance(exc, (FileNotFoundError, NotADirectoryError))
    return False


def _remove_missing_record(repo_root: Path, path: Path) -> str:
    """Remove the one record of missing ``path``; return why it stays."""
    entries = _registry(repo_root)
    if isinstance(entries, str):
        return entries
    matches = [entry for entry in entries if Path(entry.path).resolve() == path]
    if not matches:
        return ""  # another removal already finished it
    if len(matches) > 1:
        return f"git holds {len(matches)} records for {path}"
    if not _is_missing(path):
        # With a folder there, git would delete the folder as well.
        return f"a folder is back at {path}"
    removed = _git(repo_root, "worktree", "remove", matches[0].path)
    return removed if isinstance(removed, str) else ""


def _release_record(repo_root: Path, tombstone: Path) -> str:
    """Remove the tombstone's own record, if any; return why it stays."""
    admin = _admin_dir(tombstone)
    if admin is None or not admin.is_dir():
        return ""
    try:
        link = Path((admin / "gitdir").read_text(encoding="utf-8").strip())
    except OSError as exc:
        return f"its git record is unreadable: {exc}"
    path = (admin / link).resolve().parent
    if path != tombstone.resolve() and (current := _admin_dir(path)) is not None:
        if current.resolve() == admin.resolve():
            return ""  # the record's name now belongs to the worktree at path
    # A tombstone is named for its worktree and sits in that worktree's home.
    name = tombstone.name.removeprefix(TOMBSTONE_PREFIX).rpartition("-")[0]
    home = _tombstone_home(repo_root.resolve(), path)
    if path.name != name or home != tombstone.parent.resolve():
        return f"its git record now names {path}"
    if refused := _remove_missing_record(repo_root, path):
        return refused
    return f"git still records {path}" if admin.is_dir() else ""


def _finish(repo_root: Path, leftovers: list[Path]) -> list[WorktreeRemoval]:
    results = []
    for leftover in leftovers:
        if refused := _release_record(repo_root, leftover):
            results.append(
                WorktreeRemoval(
                    False,
                    f"tombstone {leftover} is kept: {refused}. The next sweep "
                    "retries it; unlock or restore that worktree if this repeats",
                )
            )
            continue
        try:
            shutil.rmtree(leftover)
        except OSError as exc:
            # Git no longer registers it. A tombstone another sweep already
            # deleted is removed; anything still on disk is named for retry.
            if isinstance(exc, FileNotFoundError) and not leftover.exists():
                results.append(WorktreeRemoval(True))
            else:
                results.append(
                    WorktreeRemoval(
                        True, f"tombstone {leftover} not yet deleted: {exc}"
                    )
                )
        else:
            results.append(WorktreeRemoval(True))
    return results


def _git(repo_root: Path, *args: str) -> str | bytes:
    """Run git on its own fixed clock: stdout as bytes, or why it failed as str."""
    command = ["git", "-C", str(repo_root), *args]
    try:
        result = subprocess.run(command, capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"git {' '.join(args)} failed: {exc}"
    if result.returncode != 0:
        detail = result.stderr.decode(errors="replace").strip().splitlines()
        return f"git {' '.join(args)} failed: " + (
            detail[0] if detail else f"exit {result.returncode}"
        )
    return result.stdout


def _remove_empty_parent(parent: Path) -> None:
    if parent.name in (".worktrees", "worktrees") or "/.worktrees/" not in f"{parent}/":
        return
    try:
        if not any(parent.iterdir()):
            parent.rmdir()
    except OSError:
        pass


__all__ = [
    "MANAGED_ROOTS",
    "REMOVAL_MIN_BUDGET_S",
    "TOMBSTONE_PREFIX",
    "WorktreeRemoval",
    "finish_tombstones",
    "remove_missing_managed_records",
    "remove_stray_folder",
    "remove_worktree",
    "removal_deferral",
    "tombstones",
]
