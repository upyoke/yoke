"""A lane's dirty files before merge: Yoke's to commit, the rest to refuse."""

from __future__ import annotations

from dataclasses import dataclass, field

from yoke_core.domain.bookkeeping_commit import commit_only, dirty_paths
from yoke_core.domain.classify_dirty_files import is_yoke_managed_pattern


@dataclass(frozen=True)
class LaneDirt:
    """``user_dirty`` blocks the merge; ``refusal`` names a failed commit."""

    user_dirty: list[str] = field(default_factory=list)
    refusal: str = ""
    committed: bool = False


def lane_bookkeeping(
    worktree_path: str, *, branch: str, retry: str, direct: bool = False
) -> LaneDirt:
    """Commit the lane's Yoke-managed files when nothing else is dirty.

    Any other dirty path, staged or not, blocks the merge and nothing is
    committed: the person sorts out their own changes first. A direct
    landing commits nothing, because a commit would move the lane before
    the host accepts it.
    """
    dirty = dirty_paths(worktree_path)
    if direct:
        return LaneDirt(user_dirty=dirty)
    user_dirty = [path for path in dirty if not is_yoke_managed_pattern(path)]
    if user_dirty:
        return LaneDirt(user_dirty=user_dirty)
    outcome = commit_only(
        worktree_path,
        dirty,
        f"chore: auto-commit Yoke-managed files before merge [{branch}]",
        retry=retry,
    )
    return LaneDirt(refusal=outcome.refusal, committed=outcome.committed)


__all__ = ["LaneDirt", "lane_bookkeeping"]
