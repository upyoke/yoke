"""Commit Yoke's own bookkeeping files and nothing else.

Every process in a checkout shares its index, so a path-less ``git commit``
takes whatever anyone staged. A bookkeeping commit therefore names its
paths with ``--only`` and refuses before touching the index when something
outside those paths is already staged: that change belongs to whoever
staged it.

Paths are read NUL-separated so quoted, non-ASCII and renamed paths arrive
exactly as git stores them.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Sequence

from yoke_contracts.refusal_recovery import compose_refusal


@dataclass(frozen=True)
class BookkeepingCommit:
    """``committed`` when a commit landed; ``refusal`` names why none did."""

    committed: bool
    refusal: str = ""


def _git(repo_root: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        # Literal pathspecs: a path named ``*.md`` means that one file.
        ["git", "--literal-pathspecs", "-C", repo_root, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _normalize(path: str) -> str:
    return path.replace("\\", "/")


def dirty_paths(repo_root: str) -> list[str]:
    """Every path ``git status`` reports, both sides of a rename or copy."""
    status = _git(repo_root, "status", "--porcelain", "-z", "--untracked-files=all")
    fields = status.stdout.split("\0")
    paths: list[str] = []
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.append(entry[3:])
        if entry[0] in "RC" or entry[1] in "RC":
            if index < len(fields) and fields[index]:
                paths.append(fields[index])
            index += 1
    return paths


def staged_paths(repo_root: str) -> list[str]:
    """Paths the shared index holds for the next commit, renames split."""
    staged = _git(repo_root, "diff", "--cached", "--name-only", "--no-renames", "-z")
    return [path for path in staged.stdout.split("\0") if path]


def commit_only(
    repo_root: str,
    paths: Sequence[str],
    message: str,
    *,
    retry: str,
) -> BookkeepingCommit:
    """Stage and commit exactly ``paths``; refuse if anything else is staged.

    ``retry`` names the command to rerun once the person has dealt with
    their staged changes.
    """
    owned = list(dict.fromkeys(_normalize(path) for path in paths if path))
    if not owned:
        return BookkeepingCommit(committed=False)
    foreign = [path for path in staged_paths(repo_root) if path not in owned]
    if foreign:
        listed = "\n".join(f"  - {path}" for path in foreign)
        return BookkeepingCommit(
            committed=False,
            refusal=compose_refusal(
                "Yoke will not commit its bookkeeping while changes it did not "
                f"write are staged in {repo_root}:\n{listed}\n",
                recovery="Commit those changes yourself, or unstage them with "
                "`git restore --staged -- <path>`, then rerun " + retry,
            ),
        )
    # A rename's old side may already be gone from disk and index alike;
    # ``git add`` refuses such a path, and there is nothing left to stage.
    indexed = set(_git(repo_root, "ls-files", "-z", "--", *owned).stdout.split("\0"))
    stageable = [
        path
        for path in owned
        if path in indexed or os.path.lexists(os.path.join(repo_root, path))
    ]
    if stageable:
        added = _git(repo_root, "add", "-A", "--", *stageable)
        if added.returncode != 0:
            return _git_refusal("stage", repo_root, added, retry)
    if _git(repo_root, "diff", "--cached", "--quiet", "--", *owned).returncode == 0:
        return BookkeepingCommit(committed=False)
    commit = _git(repo_root, "commit", "-m", message, "--only", "--", *owned)
    if commit.returncode != 0:
        return _git_refusal("commit", repo_root, commit, retry)
    return BookkeepingCommit(committed=True)


def _git_refusal(
    verb: str, repo_root: str, failed: subprocess.CompletedProcess[str], retry: str
) -> BookkeepingCommit:
    detail = (failed.stderr or failed.stdout or "").strip() or f"exit {failed.returncode}"
    return BookkeepingCommit(
        committed=False,
        refusal=compose_refusal(
            f"git could not {verb} Yoke's bookkeeping files in {repo_root}: {detail}",
            recovery=f"Fix the cause git names, then rerun {retry}",
        ),
    )


__all__ = ["BookkeepingCommit", "commit_only", "dirty_paths", "staged_paths"]
