"""Decide whether a moved target advanced only by release pin commits."""

from yoke_core.domain import standalone_item_merge_git as git
from yoke_core.domain.deployment_run_release_output import RELEASE_PIN_SUBJECT_PREFIX

PIN_REFRESH_ATTEMPTS = 2


def pin_only_advance(repo_root: str, target: str, *, since: str) -> str:
    """The subjects the host's target gained after ``since``, if all are pins.

    ``since`` is the base the rejected candidate was built on. Only then may
    the merge rebuild on the new target without re-verifying the lane: a pin
    changes release metadata, never the code the lane was verified against.

    The refusal being judged changed nothing, so this reads the host's tip and
    fetches its objects without moving a ref: the empty ``--refmap`` keeps the
    fetch from also updating ``origin/<target>``.
    """
    if not since:
        return ""
    tip = git.remote_head_of(repo_root, target)
    if not tip:
        return ""
    fetched = git._git(
        repo_root, "fetch", "--no-tags", "--no-write-fetch-head", "--refmap=",
        "origin", f"refs/heads/{target}",
    )
    if fetched.returncode:
        return ""
    result = git._git(repo_root, "log", "--format=%s", f"{since}..{tip}")
    subjects = result.stdout.splitlines()
    pins = result.returncode == 0 and all(
        subject.startswith(RELEASE_PIN_SUBJECT_PREFIX) for subject in subjects
    )
    return "\n".join(subjects) if pins else ""
