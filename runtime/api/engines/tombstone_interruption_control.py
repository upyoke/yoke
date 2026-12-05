"""Kill a real lane removal at one step, to prove that a later sweep recovers.

Test tree only; no shipped package contains or imports it. Run it under the
build being proved, against a throwaway repository marked for it:

    git -C REPO config yoke-test.throwaway true
    python tombstone_interruption_control.py REPO LANE STEP

STEP is ``renamed`` (before the record is removed), ``record-removed`` (before
anything is deleted) or ``partly-deleted`` (after one file is). The process
ends at once with exit code 86, so no cleanup code runs. It refuses any
repository without the mark, and any lane outside ``REPO/.worktrees``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

INTERRUPTED_EXIT = 86
STEPS = ("renamed", "record-removed", "partly-deleted")


def _die(*_args, **_kwargs):
    os._exit(INTERRUPTED_EXIT)


def _die_partway(tombstone):
    next(p for p in sorted(Path(tombstone).iterdir()) if p.name != ".git").unlink()
    _die()


def main(argv: list[str]) -> int:
    if len(argv) != 3 or argv[2] not in STEPS:
        print(f"usage: REPO LANE {{{'|'.join(STEPS)}}}", file=sys.stderr)
        return 2
    repo, lane, step = Path(argv[0]).resolve(), Path(argv[1]).resolve(), argv[2]
    mark = subprocess.run(
        ["git", "-C", str(repo), "config", "--local", "--get", "yoke-test.throwaway"],
        capture_output=True,
        text=True,
    )
    if mark.stdout.strip() != "true" or lane.parent != repo / ".worktrees":
        print(
            "refused: mark a throwaway repository with `git config "
            "yoke-test.throwaway true` and name a lane in its .worktrees",
            file=sys.stderr,
        )
        return 2

    from yoke_core.engines import worktree_removal

    print(f"worktree_removal: {worktree_removal.__file__}", flush=True)
    if step == "renamed":
        worktree_removal._finish = _die
    else:
        worktree_removal.shutil.rmtree = (
            _die if step == "record-removed" else _die_partway
        )
    result = worktree_removal.remove_worktree(repo, lane)
    print(f"not interrupted: {result}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
