"""Client facts for the main-checkout write guard.

The guard (``yoke_core.domain.lint_lane_main_write``) runs on the authority,
which derives write targets from the payload and the session's claims. Three
answers about those targets exist only on this machine: the path an operand
resolves to (``~``, the command's cwd, symlinks), whether the checkout's
ignore rules or Git metadata directories cover it, and which lane worktrees
are still on disk.

This probe does not re-derive the guard's write-position analysis. It
answers for every path-shaped operand the payload names — a superset of the
targets the guard can extract — keyed by the operand exactly as written, so
the guard looks its own targets up by the same text.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Iterable, Mapping

from yoke_contracts.hook_runner import client_facts as cf
from yoke_contracts.hook_runner.bash_paths import (
    BashPathResolutionError,
    resolve_bash_path,
    canonical_native_path,
)
from yoke_contracts.hook_runner.shell_parse import (
    ShellParse,
    advance_cwd,
    cd_destination,
)

from yoke_harness.hooks import git_answer_stamps as stamps_
from yoke_harness.hooks.local_policy_common import cwd_from_payload, tool_input

_GIT_TIMEOUT_S = 5
#: Bounds the probe on very long command bodies.
_MAX_OPERANDS = 64
# Runs of characters that can form one path operand. Quotes, shell
# operators, assignment and substitution syntax all end an operand, so
# ``X=/a/b``, ``> out.txt``, ``open("x/y", "w")`` and patch headers each
# yield their path.
_OPERAND_RE = re.compile(r"[^\s'\"<>|;&()=$`,]+")


def _path_shaped(text: str) -> bool:
    return not text.startswith("-") and (
        "/" in text or "." in text or text.startswith("~")
    )


def _operands(payload: Mapping[str, object], command: str, cwd: str) -> list[str]:
    found: list[str] = []
    data = tool_input(dict(payload))
    for key in ("file_path", "filePath", "path", "notebook_path"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            found.append(value)
    # The guard falls back to the command's cwd for a write with no operand.
    found.append(cwd)
    found.extend(t for t in _OPERAND_RE.findall(command) if _path_shaped(t))
    return list(dict.fromkeys(found))[:_MAX_OPERANDS]


def execution_cwd(payload: Mapping[str, object], shell: ShellParse) -> str:
    """The directory the payload's command runs in, as the write guard sees it.

    The declared call workdir, else the session cwd, then each leading plain
    ``cd DIR`` segment of the shared parse, stopping at the first segment that
    is not one or at a destination this machine cannot resolve without running
    the shell. One answer serves every operand, so a later ``cd`` does not
    move it: the guard resolves its fallback the same way.
    """
    data = tool_input(dict(payload))
    declared = data.get("workdir") or data.get("working_directory")
    cwd = (
        declared
        if isinstance(declared, str) and declared
        else cwd_from_payload(dict(payload))
    )
    cwd = canonical_native_path(os.path.expanduser(cwd))
    for segment in shell.segments:
        if segment.assignments and not segment.argv:
            continue
        destination = cd_destination(segment.argv)
        moved = (
            advance_cwd(cwd, destination, shell=shell.shell)
            if destination is not None
            else ""
        )
        if not moved:
            break
        cwd = moved
    return cwd


def _resolve(raw: str, cwd: str, shell: str = "bash") -> str:
    return resolve_bash_path(raw, cwd, shell=shell)


def _observe(found: dict, failed: dict, raw: str, cwd: str, shell: str) -> None:
    try:
        found[raw] = _resolve(raw, cwd, shell)
    except BashPathResolutionError as exc:
        failed[raw] = str(exc)


def _repo_root(path: str) -> str:
    # ``os.path.exists`` answers False on any OSError, so a data string that
    # is too long to name a file (ENAMETOOLONG) has no repository rather
    # than raising and losing the whole fact; ``Path.exists`` re-raises it.
    for candidate in (Path(path), *Path(path).parents):
        if os.path.exists(os.path.join(candidate, ".git")):
            return str(candidate)
    return ""


def _git(
    repo: str, args: list[str], stdin: str = ""
) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(
            ["git", "-C", repo, *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=_GIT_TIMEOUT_S,
        )
    except (OSError, subprocess.SubprocessError):
        return None


# The resident answers every hook on the machine, and each Git call is a
# process spawn costing about 10 ms. Every answer is reused only while the
# files and Git state it depends on are unchanged.
_CACHE_LIMIT = 64
_IGNORE_CACHE_LIMIT = 4096
_git_dirs_cache: dict[tuple[str, int], list[str]] = {}
_worktrees_cache: dict[str, tuple[tuple, list[str]]] = {}
_ignore_cache: dict[tuple[str, str], tuple[tuple, bool]] = {}


def _remember(cache: dict, key, value, limit: int = _CACHE_LIMIT) -> None:
    if len(cache) >= limit:
        cache.pop(next(iter(cache)))
    cache[key] = value


def _git_dirs(repo: str) -> list[str]:
    """The checkout's common and own Git directories; empty when unknown."""
    try:
        key = (repo, os.stat(os.path.join(repo, ".git")).st_ino)
    except OSError:
        key = None
    if key is not None and key in _git_dirs_cache:
        return _git_dirs_cache[key]
    probe = _git(
        repo, ["rev-parse", "--path-format=absolute", "--git-common-dir", "--git-dir"]
    )
    if probe is None or probe.returncode != 0:
        return []
    roots = [canonical_native_path(p) for p in probe.stdout.splitlines() if os.path.isabs(p)]
    if key is not None:
        _remember(_git_dirs_cache, key, roots)
    return roots


def _ignored(repo: str, paths: Iterable[str]) -> dict[str, bool | None]:
    """Exclude proven Git metadata and ignored files from source-write policy."""
    paths = list(paths)
    roots = _git_dirs(repo)
    metadata = {
        path
        for path in paths
        if any(path == root or path.startswith(root + os.sep) for root in roots)
    }
    answers: dict[str, bool | None] = {path: True for path in metadata}
    repo = os.path.realpath(repo)
    source_paths = [
        path
        for path in paths
        if path not in metadata and (path == repo or path.startswith(repo + os.sep))
    ]
    answers.update({path: None for path in paths if path not in metadata})
    if not source_paths:
        return answers
    repo_stamp = stamps_.ignore_rules_stamp(repo, roots, _git)
    stamps = {
        path: (repo_stamp, stamps_.path_rules_stamp(repo, path))
        if repo_stamp is not None
        else None
        for path in source_paths
    }
    unknown = []
    for path in source_paths:
        cached = _ignore_cache.get((repo, path))
        if stamps[path] is not None and cached is not None and cached[0] == stamps[path]:
            answers[path] = cached[1]
        else:
            unknown.append(path)
    if not unknown:
        return answers
    result = _git(repo, ["check-ignore", "-z", "--stdin"], "\0".join(unknown) + "\0")
    # 0: some ignored, 1: none ignored, anything else: no usable answer.
    if result is None or result.returncode not in (0, 1):
        answers.update({path: None for path in unknown})
        return answers
    ignored = {canonical_native_path(p) for p in result.stdout.split("\0") if p}
    repo_after = stamps_.ignore_rules_stamp(repo, roots, _git)
    for path in unknown:
        answers[path] = path in ignored
        # Cache only an answer bracketed by one unchanged set of rules.
        if (
            stamps[path] is not None
            and repo_after == repo_stamp
            and stamps_.path_rules_stamp(repo, path) == stamps[path][1]
        ):
            _remember(
                _ignore_cache, (repo, path), (stamps[path], answers[path]), _IGNORE_CACHE_LIMIT
            )
    return answers


def _worktrees(repo: str) -> list[str]:
    dirs = _git_dirs(repo)
    stamp = stamps_.worktrees_stamp(dirs[0]) if dirs else None
    cached = _worktrees_cache.get(repo)
    if stamp is not None and cached is not None and cached[0] == stamp:
        listed = cached[1]
    else:
        result = _git(repo, ["worktree", "list", "--porcelain"])
        if result is None or result.returncode != 0:
            return []
        listed = [
            line[len("worktree ") :]
            for line in result.stdout.splitlines()
            if line.startswith("worktree ")
        ]
        # A worktree added while Git listed would make the listing older
        # than its stamp; cache only an answer bracketed by one stamp.
        if stamp is not None and stamps_.worktrees_stamp(dirs[0]) == stamp:
            _remember(_worktrees_cache, repo, (stamp, listed))
    return [canonical_native_path(path) for path in listed if os.path.isdir(path)]


def write_targets_fact(payload: Mapping[str, object], shell: ShellParse) -> dict:
    """Report resolution, ignore status and live lanes for every operand."""
    cwd = execution_cwd(payload, shell)
    operands = _operands(payload, shell.command, cwd)
    operands.extend(
        token
        for segment in shell.segments
        for token in segment.argv
        if _path_shaped(token)
    )
    # No OS call can name a path containing NUL, and ``os.path.realpath``
    # raises ValueError on one, so such an operand gets no answer.
    # Each operand is a superset candidate, so one that does not resolve
    # loses only its own answer: the guard refuses it only if it uses it.
    resolved: dict[str, str] = {}
    failed: dict[str, str] = {}
    kind = shell.shell if shell.command else "powershell"
    for raw in dict.fromkeys(operands):
        if "\0" not in raw:
            _observe(resolved, failed, raw, cwd, kind)
    # Mount answers are Git Bash's alone: PowerShell or a native tool reads
    # ``/tmp`` as a drive-root folder, which must never stand in for a Git
    # Bash root, least of all one cygpath could not resolve.
    mount_paths = (
        {raw: path for raw, path in resolved.items() if raw.startswith("/")}
        if kind == "bash"
        else {}
    )
    unresolved = failed if kind == "bash" else {}
    if os.name == "nt":
        from yoke_contracts.free_paths import STATIC_FREE_PATH_PREFIXES

        for root in STATIC_FREE_PATH_PREFIXES:
            _observe(mount_paths, unresolved, root, cwd, "bash")
    canonical = {}
    data = tool_input(dict(payload))
    native_paths = [
        cwd,
        payload.get("cwd"),
        data.get("workdir"),
        data.get("working_directory"),
        str(Path.home()),
    ]
    native_paths.extend(
        raw if os.path.isabs(raw) else os.path.join(cwd, raw)
        for raw in resolved
        if not (os.name == "nt" and raw.startswith("/"))
    )
    for raw in native_paths:
        if not isinstance(raw, str) or not raw:
            continue
        for ancestor in (Path(raw), *Path(raw).parents):
            key = str(ancestor).replace("\\", "/").rstrip("/")
            if key:
                canonical[key] = (
                    canonical_native_path(str(ancestor)).replace("\\", "/").rstrip("/")
                    or "/"
                )
    by_repo: dict[str, list[str]] = {}
    cwd_repo = _repo_root(cwd)
    for path in resolved.values():
        repo = _repo_root(path) or cwd_repo
        if repo:
            by_repo.setdefault(repo, []).append(path)
    ignored: dict[str, bool | None] = {}
    worktrees: set[str] = set()
    for repo, paths in by_repo.items():
        ignored.update(_ignored(repo, dict.fromkeys(paths)))
        worktrees.update(_worktrees(repo))
    entries = {
        raw: {"path": path, "ignored": ignored.get(path)}
        for raw, path in resolved.items()
    }
    return cf.client_fact(
        cf.WRITE_TARGETS_KEY,
        {
            "paths": entries,
            "worktrees": sorted(worktrees),
            "bash_paths": {
                "windows": os.name == "nt",
                "tmpdir": canonical_native_path(os.environ["TMPDIR"])
                if os.path.isabs(os.environ.get("TMPDIR", ""))
                else "",
                "home": canonical_native_path(str(Path.home())),
                "mount_paths": mount_paths,
                "unresolved": unresolved,
                "canonical": canonical,
            },
        },
    )


__all__ = ["write_targets_fact"]
