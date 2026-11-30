"""Merge and check a direct delivery without moving the lane branch.

A direct push may change nothing local until the host accepts it, but the
project's checks need the merged files in the lane folder. So the merge is
built there on a detached HEAD. :func:`begin` saves the starting branch, head
and status in that worktree's private Git directory, :func:`seal` names the
commit the checks cover, and :func:`settle` ends the merge: the lane branch
moves to the sealed commit when the target holds it, and otherwise the folder
returns to the saved start. The saved record outlives a crash, so
:func:`recover` settles the lane on the next merge or Doctor run.

Settling never forces a checkout. It refuses, and leaves everything in place,
when the folder holds a commit or a pending merge this module cannot prove
the merge made itself.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from yoke_contracts import platform_process
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.lane_published_candidates import lane_git_dir, published


class DirectLaneError(RuntimeError):
    """The lane cannot enter or leave its detached merge; says what to do."""


@dataclass
class LaneStart:
    """Where the lane was, and every commit this merge has checked out."""

    branch: str
    head: str
    status: str
    base_ref: str
    pid: int
    started: Optional[float]
    known: list[str] = field(default_factory=list)
    candidate: str = ""


def _status(lane: str) -> str:
    read = git._git(lane, "status", "--porcelain", "--untracked-files=all")
    if read.returncode != 0:
        raise DirectLaneError(
            f"direct_lane_unreadable: git status failed in {lane}: "
            f"{(read.stderr or read.stdout or '').strip()}. Repair the checkout, then rerun."
        )
    return read.stdout


def _branch(lane: str) -> str:
    return git.git_out(lane, "symbolic-ref", "--quiet", "--short", "HEAD")


def _head(lane: str) -> str:
    return git.git_out(lane, "rev-parse", "--verify", "HEAD^{commit}")


def _record_path(lane: str) -> Path:
    directory = lane_git_dir(lane)
    if directory is None:
        raise DirectLaneError(f"direct_lane_unreadable: {lane} is not a Git checkout.")
    return directory / "yoke-direct-merge.json"


def _save(lane: str, start: LaneStart) -> None:
    path = _record_path(lane)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(asdict(start)), encoding="utf-8")
    os.replace(pending, path)


def load(lane: str) -> Optional[LaneStart]:
    """The merge this lane is in, or was in when its process died."""
    if not lane or not Path(lane).is_dir() or lane_git_dir(lane) is None:
        return None
    path = _record_path(lane)
    if not path.is_file():
        return None
    try:
        return LaneStart(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError) as exc:
        raise DirectLaneError(
            f"direct_lane_record_unreadable: {path}: {exc}. Check out the lane's own "
            f"branch in {lane}, remove that file, then rerun."
        ) from exc


def is_running(start: LaneStart) -> bool:
    """Whether another live process owns this merge."""
    if start.pid == os.getpid():
        return False
    try:
        return platform_process.pid_alive(start.pid, start.started)
    except OSError:
        return True


def busy_refusal(lane: str, start: LaneStart) -> str:
    return compose_refusal(
        f"direct_lane_busy: a running merge (PID {start.pid}) is checking "
        f"{start.branch} in {lane}, which is detached until it ends",
        recovery="leave the lane alone, wait for that merge to end, then rerun the same command",
    )


def open_refusal(lane: str) -> str:
    """Why this lane cannot be read as a candidate right now; empty when it can."""
    try:
        start = load(lane)
    except DirectLaneError as exc:
        return str(exc)
    if start is None:
        return ""
    if is_running(start):
        return busy_refusal(lane, start)
    if _branch(lane):
        return ""
    return compose_refusal(
        f"direct_lane_interrupted: a merge of {start.branch} died and left {lane} detached",
        recovery="rerun that item's `yoke merge item` command, or run "
        "`yoke doctor run --only worktree-health --fix`, which puts the lane back",
    )


def _adds_only_merges(lane: str, commit: str, start: LaneStart) -> bool:
    """Whether ``commit`` is the lane head plus the target and merges, nothing else."""
    if not git.is_ancestor(lane, start.head, commit):
        return False
    extra = git._git(
        lane, "rev-list", "--no-merges", commit, f"^{start.head}", f"^{start.base_ref}"
    )
    return extra.returncode == 0 and not extra.stdout.strip()


def begin(lane: str, *, repo_root: str, branch: str, base_ref: str) -> None:
    """Save the lane's start and detach it, continuing an earlier candidate.

    A candidate an earlier attempt published as ``origin/<branch>`` is where
    this one starts when it adds only the target to the lane head: its checks
    still count, and the next publication builds on it.
    """
    common = git.git_out(lane, "rev-parse", "--path-format=absolute", "--git-common-dir")
    directory = lane_git_dir(lane)
    if directory is None or Path(common).resolve() == directory.resolve() or (
        _branch(lane) != branch
    ):
        raise DirectLaneError(compose_refusal(
            f"direct_lane_missing: {branch} is not checked out in its own lane folder, "
            f"and a direct merge never builds in the main checkout {repo_root}; "
            "nothing changed",
            recovery=f"check {branch} out in a separate folder with "
            f"`git worktree add`, then rerun the same command",
        ))
    start = LaneStart(
        branch=branch,
        head=_head(lane),
        status=_status(lane),
        base_ref=base_ref,
        pid=os.getpid(),
        started=platform_process.start_token(os.getpid()),
    )
    earlier = git.git_out(lane, "rev-parse", "--verify", f"refs/remotes/origin/{branch}")
    resume = (
        earlier
        if earlier and earlier in published(lane) and _adds_only_merges(lane, earlier, start)
        else start.head
    )
    start.known = [start.head, resume]
    _save(lane, start)
    detached = git._git(lane, "checkout", "--quiet", "--detach", resume)
    if detached.returncode != 0:
        detail = (detached.stderr or detached.stdout or "").strip()
        raise DirectLaneError(
            f"direct_lane_detach_failed: {lane}: {detail}. Fix the cause, then rerun."
        )


def seal(lane: str) -> str:
    """Record the lane's HEAD as the one commit to check and deliver."""
    start = load(lane)
    head = _head(lane)
    if start is None or not head:
        raise DirectLaneError(
            f"direct_lane_record_missing: {lane} has no saved start; rerun the merge."
        )
    start.known.append(head)
    start.candidate = head
    _save(lane, start)
    return head


def keep_unsealed(lane: str) -> None:
    """Record a commit the merge steps made before failing, so settling may leave it."""
    start = load(lane)
    if start is not None and not start.candidate and not _branch(lane):
        start.known.append(_head(lane))
        _save(lane, start)


def _merge_tree(lane: str, ours: str, theirs: str) -> str:
    merged = git._git(lane, "merge-tree", "--write-tree", ours, theirs)
    return (merged.stdout or "").strip() if merged.returncode == 0 else ""


def _ours(lane: str, commit: str, start: LaneStart) -> bool:
    """Whether this merge made ``commit``: recorded, target history, or a clean merge."""
    if commit in start.known or git.is_ancestor(lane, commit, start.base_ref):
        return True
    parents = git.git_out(lane, "rev-list", "--parents", "-n1", commit).split()[1:]
    return (
        len(parents) == 2
        and _ours(lane, parents[0], start)
        and git.is_ancestor(lane, parents[1], start.base_ref)
        and _merge_tree(lane, *parents)
        == git.git_out(lane, "rev-parse", f"{commit}^{{tree}}")
    )


def _drop_pending_merge(lane: str, start: LaneStart) -> None:
    """Abort a pending merge only when it is exactly what Git itself produced."""
    theirs = git.git_out(lane, "rev-parse", "--quiet", "--verify", "MERGE_HEAD")
    if not theirs:
        return
    expected = _merge_tree(lane, "HEAD", theirs)
    untouched = (
        bool(expected)
        and git.is_ancestor(lane, theirs, start.base_ref)
        and git._git(lane, "diff", "--quiet").returncode == 0
        and git.git_out(lane, "write-tree") == expected
    )
    if not untouched or git._git(lane, "merge", "--abort").returncode != 0:
        raise DirectLaneError(
            f"direct_lane_merge_pending: {lane} is detached with a merge of "
            f"{theirs[:12]} in progress that may hold your edits, so nothing was "
            f"discarded. Save anything you need, run `git -C {lane} merge --abort`, "
            "then rerun."
        )


def _leave_detached(lane: str, start: LaneStart) -> None:
    _drop_pending_merge(lane, start)
    head = _head(lane)
    if not head or not _ours(lane, head, start):
        raise DirectLaneError(
            f"direct_lane_unknown_commit: {lane} is detached at {head or 'an unreadable commit'}, "
            f"which this merge did not make, so it was left there. Keep it with "
            f"`git -C {lane} branch <name> {head}`, run `git -C {lane} checkout "
            f"{start.branch}`, then rerun."
        )


def _advance_branch(lane: str, start: LaneStart) -> None:
    """Fast-forward the lane branch to the delivered commit, if it has not moved."""
    if not git.is_ancestor(lane, start.head, start.candidate):
        raise DirectLaneError(
            f"direct_lane_diverged: delivered commit {start.candidate} does not contain "
            f"{start.branch} at {start.head}. Inspect both commits in {lane} before rerunning."
        )
    if _branch(lane) == start.branch:
        moved = git._git(lane, "merge", "--ff-only", start.candidate)
    else:
        ref = f"refs/heads/{start.branch}"
        moved = git._git(lane, "update-ref", ref, start.candidate, start.head)
    if moved.returncode != 0:
        detail = (moved.stderr or moved.stdout or "").strip()
        raise DirectLaneError(
            f"direct_lane_advance_failed: {start.branch} could not move to the delivered "
            f"commit {start.candidate}: {detail}. Fix the cause, then rerun."
        )


def settle(lane: str, *, landed: bool = False) -> str:
    """End the lane's merge and return its expected head; empty when none is open.

    ``landed`` is the host's acceptance; a crashed merge reads the target instead.
    Raises :class:`DirectLaneError` when the lane cannot be put back, or is
    back on its branch but differs from the state it should be in.
    """
    start = load(lane)
    if start is None:
        return ""
    current = _branch(lane)
    if current and current != start.branch:
        raise DirectLaneError(
            f"direct_lane_other_branch: {lane} is on {current}, not {start.branch}. Run "
            f"`git -C {lane} checkout {start.branch}`, then rerun."
        )
    if not current:
        _leave_detached(lane, start)
    landed = bool(start.candidate) and (
        landed or git.is_ancestor(lane, start.candidate, start.base_ref)
    )
    expected = start.candidate if landed else start.head
    if landed and git.head_of(lane, start.branch) == start.head != start.candidate:
        _advance_branch(lane, start)
    if not current:
        back = git._git(lane, "checkout", "--quiet", start.branch)
        if back.returncode != 0:
            detail = (back.stderr or back.stdout or "").strip()
            raise DirectLaneError(
                f"direct_lane_restore_failed: {lane} could not return to "
                f"{start.branch}: {detail}. Nothing was discarded; fix the cause, then rerun."
            )
    different = []
    if _branch(lane) != start.branch:
        different.append(f"its branch is {_branch(lane) or 'detached'}")
    if _head(lane) != expected:
        different.append(f"its head is {_head(lane)}, expected {expected}")
    status = _status(lane)
    if status != start.status:
        different.append(f"its status changed to:\n{status.rstrip() or '(clean)'}")
    if _branch(lane) == start.branch:
        _record_path(lane).unlink(missing_ok=True)
    if different:
        raise DirectLaneError(
            f"direct_lane_differs: {lane} is not as the merge found it: "
            f"{'; '.join(different)}\nNothing was discarded. Review those changes, then rerun."
        )
    return expected


def recover(lane: str) -> str:
    """Settle a lane whose merge died; refuse while that merge still runs.

    Returns what it did, or ``""`` when no merge was open.
    """
    start = load(lane)
    if start is None:
        return ""
    if is_running(start):
        raise DirectLaneError(busy_refusal(lane, start))
    head = settle(lane)
    return f"Recovered {lane} from an interrupted merge: {start.branch} is at {head[:12]}."


__all__ = [
    "DirectLaneError", "LaneStart", "begin", "busy_refusal", "is_running",
    "keep_unsealed", "load", "open_refusal", "recover", "seal", "settle",
]
