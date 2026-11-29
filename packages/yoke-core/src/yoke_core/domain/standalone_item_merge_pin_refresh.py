"""Decide whether a moved target advanced only by release pin commits."""

from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.deployment_run_release_output import RELEASE_PIN_SUBJECT_PREFIX

PIN_REFRESH_ATTEMPTS = 2


def pin_only_advance(repo_root: str, target: str, *, since: str) -> bool:
    """Whether every commit ``origin/<target>`` gained after ``since`` is a pin.

    ``since`` is the base the rejected candidate was built on. Only then may
    the merge rebuild on the new target without re-verifying the lane: a pin
    changes release metadata, never the code the lane was verified against.
    """
    if not since:
        return False
    fetched = git._git(repo_root, "fetch", "origin", target)
    if fetched.returncode:
        return False
    result = git._git(repo_root, "log", "--format=%s", f"{since}..origin/{target}")
    subjects = result.stdout.splitlines()
    return (
        result.returncode == 0
        and bool(subjects)
        and all(subject.startswith(RELEASE_PIN_SUBJECT_PREFIX) for subject in subjects)
    )
