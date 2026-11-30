"""Bounded, ambient-config-free Git inspection for onboarding decisions."""

from __future__ import annotations

from pathlib import Path

from yoke_cli.config import project_git_branch
from yoke_cli.config import project_git_prerequisite
from yoke_cli.config.project_git_environment import isolated_network_git_env
from yoke_cli.config.project_git_process import NetworkGitBoundaryError, run_network_git
from yoke_cli.config.project_onboard_support import ProjectOnboardError


LOCAL_GIT_TIMEOUT_SECONDS = 5.0
LOCAL_GIT_OUTPUT_MAX_BYTES = 1024 * 1024


def run(root: Path, *args: str):
    """Run one read-only Git probe without ambient routing or credentials."""

    with isolated_network_git_env(()) as env:
        return run_network_git(
            ["git", *args],
            cwd=root,
            env=env,
            timeout_seconds=LOCAL_GIT_TIMEOUT_SECONDS,
            maximum_output_bytes=LOCAL_GIT_OUTPUT_MAX_BYTES,
        )


def current_branch(cwd: Path) -> str:
    """Return the exact attached current branch under local Git boundaries."""

    try:
        project_git_prerequisite.require_git_available()
    except project_git_prerequisite.MissingGitError as exc:
        raise ProjectOnboardError(str(exc)) from exc
    try:
        result = run(cwd, "symbolic-ref", "--quiet", "--short", "HEAD")
    except NetworkGitBoundaryError as exc:
        raise ProjectOnboardError(
            "could not resolve the current git branch within its safety boundary"
        ) from exc
    branch = result.stdout.strip()
    if result.returncode != 0 or not project_git_branch.is_valid(branch):
        detail = result.stderr.strip() or result.stdout.strip() or "no branch"
        raise ProjectOnboardError(
            f"could not resolve the current git branch in {cwd}: {detail}"
        )
    return branch


def default_branch(cwd: Path, current: str) -> str:
    """Choose an existing checkout's default branch from its local refs.

    ``origin/HEAD`` decides. Without it the answer is a guess: ``current`` when
    it is ``main`` or ``master``, else a local ``main``, then ``master``, then
    ``current``.
    """

    prefix = "refs/remotes/origin/"
    try:
        # The first commit must not land on another branch, even when a
        # removed origin left its HEAD ref behind.
        if "origin" not in run(cwd, "remote").stdout.split() and not has_commit(cwd):
            return current
        head = run(
            cwd, "rev-parse", "--verify", "--quiet", "--symbolic-full-name",
            f"{prefix}HEAD",
        ).stdout.strip()
        branch = head.removeprefix(prefix)
        if branch not in (head, "HEAD") and project_git_branch.is_valid(branch):
            return branch
        found = [
            name
            for name in ("main", "master")
            if run(
                cwd, "show-ref", "--verify", "--quiet", f"refs/heads/{name}"
            ).returncode == 0
        ]
    except (OSError, NetworkGitBoundaryError) as exc:
        raise ProjectOnboardError(
            "could not read the checkout's branches within the Git safety "
            f"boundary; check that Git works in {cwd}, then retry"
        ) from exc
    return current if current in found or not found else found[0]


def has_commit(cwd: Path) -> bool:
    """Return whether ``HEAD`` names a commit; an empty repository's is unborn."""

    try:
        project_git_prerequisite.require_git_available()
        result = run(cwd, "rev-parse", "--quiet", "--verify", "HEAD")
    except project_git_prerequisite.MissingGitError as exc:
        raise ProjectOnboardError(str(exc)) from exc
    except (OSError, NetworkGitBoundaryError) as exc:
        raise ProjectOnboardError(
            "the local Git HEAD probe exceeded its safety boundary"
        ) from exc
    return result.returncode == 0


__all__ = [
    "LOCAL_GIT_OUTPUT_MAX_BYTES",
    "LOCAL_GIT_TIMEOUT_SECONDS",
    "current_branch",
    "default_branch",
    "has_commit",
    "run",
]
