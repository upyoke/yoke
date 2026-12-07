"""Backups of what a person had at a path Yoke always owns.

Before Yoke writes its copy of a ``yoke-*`` agent or the ``yoke`` skill over
anything that differs, the existing file or folder moves to
``<harness home>/yoke-backups/<UTC time>/<name>``: beside the harness's
``agents`` and ``skills`` folders, never inside a folder a harness loads.
One install pass shares one time stamp, so its backups sit together.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List

BACKUP_FOLDER = "yoke-backups"


def backup_stamp() -> str:
    """The UTC time folder name for one install pass's backups."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def backup_root(path: Path) -> Path:
    """``<harness home>/yoke-backups`` for an agent file or the skill folder."""
    return path.parent.parent / BACKUP_FOLDER


def move_aside(existing: Path, stamp: str) -> Path:
    """Move *existing* into this pass's backup folder; a taken name gets ``.2``, ``.3``..."""
    folder = backup_root(existing) / stamp
    folder.mkdir(parents=True, exist_ok=True)
    backup, n = folder / existing.name, 1
    while os.path.lexists(backup):
        n += 1
        backup = folder / f"{existing.name}.{n}"
    os.replace(existing, backup)
    return backup


def backup_notes(roots: Iterable[Path]) -> List[str]:
    """Name each backup from the latest pass, and count older ones."""
    notes: List[str] = []
    for root in sorted(set(roots)):
        runs = sorted(run for run in root.glob("*") if run.is_dir()) if root.is_dir() else []
        if not runs:
            continue
        notes += [f"your earlier {kept.name} is kept at {kept}" for kept in sorted(runs[-1].iterdir())]
        older = sum(1 for run in runs[:-1] for _ in run.iterdir())
        if older:
            notes.append(f"{older} older backup{'s' if older > 1 else ''} kept in {root}")
    return notes


__all__ = ["BACKUP_FOLDER", "backup_notes", "backup_root", "backup_stamp", "move_aside"]
