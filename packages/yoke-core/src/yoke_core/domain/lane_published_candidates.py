"""The undelivered candidates a lane's merges published for their checks.

CI needs a direct merge's candidate on ``origin/<branch>`` before the target
accepts it. When delivery then fails the lane branch stays where it was, so
its remote copy is ahead. This list, kept in the worktree's private Git
directory, tells a commit Yoke put there from someone else's work.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from yoke_core.domain import standalone_item_merge_git as git


def lane_git_dir(lane: str) -> Optional[Path]:
    """The checkout's own Git directory; a linked worktree's is private to it."""
    found = git.git_out(lane, "rev-parse", "--absolute-git-dir")
    return Path(found) if found else None


def _path(lane: str) -> Optional[Path]:
    directory = lane_git_dir(lane)
    return directory / "yoke-published-candidates" if directory else None


def note_published(lane: str, commit: str) -> None:
    """Remember ``commit``; called before the push, so a crash cannot lose it."""
    path = _path(lane)
    if path is None:
        raise OSError(f"{lane} is not a Git checkout")
    with path.open("a", encoding="utf-8") as stream:
        stream.write(f"{commit}\n")


def published(lane: str) -> set[str]:
    path = _path(lane)
    if path is None or not path.is_file():
        return set()
    return set(path.read_text(encoding="utf-8").split())


__all__ = ["lane_git_dir", "note_published", "published"]
