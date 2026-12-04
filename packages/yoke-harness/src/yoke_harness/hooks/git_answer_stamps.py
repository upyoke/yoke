"""Stamps that say when a cached Git answer is still the answer Git would give.

The hook resident answers every hook on the machine, and each Git call is a
process spawn costing about 10 ms. A cached answer is reused only while every
file it depends on keeps the same stamp, so a changed rule, index or
configuration file reaches the next hook.

Rule and configuration files are small and may be rewritten in place within
one file-clock tick (Windows timestamps can be about 16 ms coarse), keeping
their inode, size and modification time; they are stamped by content. Git
replaces its index by renaming a lock file over it, so the index's inode
changes on every write and its stat stamp is exact.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Callable

GitRunner = Callable[..., "subprocess.CompletedProcess | None"]

_CACHE_LIMIT = 64
_excludes_file_cache: dict[str, tuple[tuple, str]] = {}


def _gitdir_mtime(entry: str) -> int | None:
    try:
        return os.stat(os.path.join(entry, "gitdir")).st_mtime_ns
    except OSError:
        return None


def worktrees_stamp(common_dir: str) -> tuple | None:
    """Changes whenever Git adds, moves or removes a linked worktree.

    Git writes a worktree's ``gitdir`` file only on add, move or repair.
    The entry directories themselves change on every lock or index write
    inside them, so their own timestamps would invalidate on routine Git use.
    """
    directory = os.path.join(common_dir, "worktrees")
    try:
        names = sorted(os.listdir(directory))
    except FileNotFoundError:
        return ("none",) if os.path.isdir(common_dir) else None
    except OSError:
        return None
    return tuple(
        (name, _gitdir_mtime(os.path.join(directory, name))) for name in names
    )


def file_stamp(path: str) -> tuple | None:
    """Identity of one file's content: absent files stamp as ``None``."""
    try:
        status = os.stat(path)
    except FileNotFoundError:
        return None
    except OSError:
        return ("unreadable",)
    return (status.st_ino, status.st_size, status.st_mtime_ns)


def content_stamp(path: str) -> bytes | tuple | None:
    """Digest of one small file's bytes: absent files stamp as ``None``."""
    try:
        with open(path, "rb") as handle:
            return hashlib.blake2b(handle.read(), digest_size=16).digest()
    except FileNotFoundError:
        return None
    except OSError:
        return ("unreadable",)


def config_files(dirs: list[str]) -> list[str]:
    """Git configuration files that can set ``core.excludesFile``."""
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(str(Path.home()), ".config")
    files = [
        os.path.join(str(Path.home()), ".gitconfig"),
        os.path.join(xdg, "git", "config"),
        os.environ.get("GIT_CONFIG_GLOBAL", ""),
    ]
    files.extend(os.path.join(d, name) for d in dirs for name in ("config", "config.worktree"))
    return [f for f in files if f]


def excludes_file(repo: str, dirs: list[str], git: GitRunner) -> str | None:
    """The global excludes file Git reads for this repository."""
    config = tuple((f, content_stamp(f)) for f in config_files(dirs))
    cached = _excludes_file_cache.get(repo)
    if cached is not None and cached[0] == config:
        return cached[1]
    probe = git(repo, ["config", "--path", "--get", "core.excludesFile"])
    if probe is None or probe.returncode not in (0, 1):
        return None
    configured = probe.stdout.strip()
    if configured:
        path = os.path.join(repo, configured)
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(str(Path.home()), ".config")
        path = os.path.join(xdg, "git", "ignore")
    if len(_excludes_file_cache) >= _CACHE_LIMIT:
        _excludes_file_cache.pop(next(iter(_excludes_file_cache)))
    _excludes_file_cache[repo] = (config, path)
    return path


def ignore_rules_stamp(repo: str, dirs: list[str], git: GitRunner) -> tuple | None:
    """Repository-wide inputs to ``git check-ignore``; ``None`` when unknown.

    The index decides which paths are tracked (a tracked path is never
    ignored); ``info/exclude``, the configuration and the global excludes file
    hold rules for every path.
    """
    if not dirs:
        return None
    excludes = excludes_file(repo, dirs, git)
    if excludes is None:
        return None
    rules = [os.path.join(dirs[0], "info", "exclude"), *config_files(dirs), excludes]
    return (
        tuple((f, file_stamp(f)) for f in (os.path.join(d, "index") for d in dirs))
        + tuple((f, content_stamp(f)) for f in rules)
    ) + (
        tuple(sorted((k, v) for k, v in os.environ.items() if k.startswith("GIT_"))),
    )


def path_rules_stamp(repo: str, path: str) -> tuple:
    """Per-path inputs: each ``.gitignore`` from the root down, and its kind.

    Directory-only patterns (``build/``) match a directory but not a file of
    the same name, so whether the path is a directory is part of the answer.
    """
    folders = [repo]
    relative = os.path.relpath(os.path.dirname(path), repo) if path != repo else os.curdir
    if relative != os.curdir and not relative.startswith(os.pardir):
        for part in relative.split(os.sep):
            folders.append(os.path.join(folders[-1], part))
    return tuple(content_stamp(os.path.join(f, ".gitignore")) for f in folders) + (
        os.path.isdir(path),
    )


__all__ = [
    "config_files",
    "content_stamp",
    "excludes_file",
    "file_stamp",
    "ignore_rules_stamp",
    "path_rules_stamp",
    "worktrees_stamp",
]
