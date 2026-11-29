"""Local ``.yoke`` views a complete project uninstall removes or names.

The seeded ``.yoke/.gitignore`` hides generated views. A complete uninstall
deletes that policy, so it first removes the regenerable board views, then
names every ``.yoke`` path still left untracked so nothing appears silently.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from yoke_cli.project_install import checkout_gate
from yoke_contracts.project_contract.install_error import ProjectInstallError

YOKE_DIR = ".yoke"
STRATEGY_DIR = ".yoke/strategy/"


def remove_board_views(root: Path) -> list[str]:
    """Delete generated ``.yoke/BOARD.md*`` views; any board render recreates them."""
    removed: list[str] = []
    for view in sorted((root / YOKE_DIR).glob("BOARD.md*")):
        if _tracked(root, view.relative_to(root).as_posix()):
            continue  # Project content: the operator chose to version it.
        if view.is_dir() and not view.is_symlink():
            shutil.rmtree(view)
        else:
            view.unlink()
        removed.append(view.relative_to(root).as_posix())
    return removed


def kept_warnings(root: Path) -> list[str]:
    """Name every ``.yoke`` path the uninstall leaves on disk untracked."""
    kept = _untracked(root)
    strategy = [path for path in kept if path.startswith(STRATEGY_DIR)]
    other = [path for path in kept if not path.startswith(STRATEGY_DIR)]
    warnings: list[str] = []
    if strategy:
        warnings.append(strategy_kept_warning(strategy))
    if other:
        warnings.append(
            "project_uninstall_local_files_kept: "
            + ", ".join(other)
            + " stay on disk untracked; commit or delete them."
        )
    return warnings


def removable_strategy_views(root: Path, manifest: dict) -> list[str]:
    """Untracked views this install created that still match their render.

    Creation comes from the manifest's ``created_strategy_files`` record and
    content from its hash; edited, pre-existing, tracked and unrecorded views
    are not listed, so they stay.
    """
    from yoke_cli.project_install.files import sha256_text

    records = dict(manifest.get("strategy_files") or {})
    removable: list[str] = []
    for rel in manifest.get("created_strategy_files") or []:
        target = root / rel
        if rel not in records or target.is_symlink() or not target.is_file():
            continue
        try:
            current = target.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if sha256_text(current) == records[rel]:
            removable.append(rel)
    return sorted(removable)


def strategy_kept_warning(paths: list[str]) -> str:
    return (
        "project_uninstall_strategy_views_kept: "
        + ", ".join(paths)
        + " stay on disk untracked as your planning content; commit or "
        "delete them."
    )


def strategy_views_to_keep(root: Path) -> list[str]:
    """Strategy views a complete uninstall will leave, read before it runs.

    Ignore rules still hide them here, so this lists every untracked file
    under ``.yoke/strategy`` rather than only the visible ones.
    """
    if not checkout_gate.is_git_checkout(root):
        return _untracked(root)
    listed = checkout_gate.run_git(
        root, "ls-files", "-z", "--others", "--", STRATEGY_DIR
    )
    if listed.returncode != 0:
        detail = listed.stderr.strip() or listed.stdout.strip() or "git ls-files failed"
        raise ProjectInstallError(
            f"project_uninstall_untracked_paths_unread: {detail}. Nothing was "
            f"removed; repair Git access in {root}, then rerun the check."
        )
    return sorted(path for path in listed.stdout.split("\0") if path)


def _tracked(root: Path, rel: str) -> bool:
    if not checkout_gate.is_git_checkout(root):
        return False
    listed = checkout_gate.run_git(root, "ls-files", "--", rel)
    return listed.returncode != 0 or bool(listed.stdout.strip())


def _untracked(root: Path) -> list[str]:
    if not checkout_gate.is_git_checkout(root):
        strategy = root / STRATEGY_DIR
        return sorted(
            path.relative_to(root).as_posix()
            for path in strategy.rglob("*")
            if path.is_file()
        ) if strategy.is_dir() else []
    listed = checkout_gate.run_git(
        root, "ls-files", "-z", "--others", "--exclude-standard", "--", YOKE_DIR
    )
    if listed.returncode != 0:
        detail = listed.stderr.strip() or listed.stdout.strip() or "git ls-files failed"
        raise ProjectInstallError(
            f"project_uninstall_untracked_paths_unread: {detail}. The Yoke layer "
            f"was removed and nothing was committed; run git status in {root} "
            "to see the .yoke paths left untracked."
        )
    return sorted(path for path in listed.stdout.split("\0") if path)
