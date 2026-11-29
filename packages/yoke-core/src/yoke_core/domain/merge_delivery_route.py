"""Choose direct push or review for one standalone landing.

One resolver per repository, asked on every landing and remembering
nothing. Review is chosen by, in order:

1. the per-item request, ``yoke merge item --pr``;
2. ``always_send_to_review=true`` in the checkout's private
   ``.yoke/project.config``;
3. a readable branch policy on ``origin`` that requires review.

Otherwise the lane is pushed directly: a policy that allows it, a checkout
with no remote, or a policy nobody can read. An unreadable policy is not a
guess either way: the push is safe because a host refusal changes nothing
locally and names the ways forward. Yoke never switches a refused push to
review on its own.

Review opens a pull or merge request on the sign-in the repository
selects: the Yoke GitHub App, the developer's ``gh``, or the developer's
``glab``. A review none of them reaches is refused with the person's
options instead, and nothing changes.
"""

from __future__ import annotations

from dataclasses import dataclass

from yoke_contracts.project_contract.file_line_policy import read_project_config
from yoke_contracts.runtime_ports.credentialed_git import get_credentialed_git

REVIEW_SETTING = "always_send_to_review"
_REVIEW_SIGN_INS = ("yoke-app", "gh", "glab")


@dataclass(frozen=True)
class DeliveryRoute:
    """``review`` or direct, why, and the refusal when review cannot open."""

    review: bool
    reason: str
    refusal: str = ""


def _always_review(repo_root: str) -> tuple[bool, str]:
    raw = read_project_config(repo_root)[0].get(REVIEW_SETTING, "").strip().lower()
    if raw in ("", "false"):
        return False, ""
    if raw == "true":
        return True, ""
    return False, (
        f"project_config_invalid: {REVIEW_SETTING}={raw!r} in "
        f"{repo_root}/.yoke/project.config is neither true nor false. Set it to "
        "true or false, or remove the line, then rerun the merge."
    )


def always_send_to_review(repo_root: str) -> bool:
    """Whether the checkout's private settings send every landing to review."""
    return _always_review(repo_root)[0]


def resolve(
    repo_root: str,
    target: str,
    *,
    per_item_review: bool,
    resume_command: str,
) -> DeliveryRoute:
    """The route for landing on ``target`` from the checkout at ``repo_root``."""
    always, invalid = _always_review(repo_root)
    if invalid:
        return DeliveryRoute(False, "", refusal=invalid)
    policy = get_credentialed_git().branch_policy(repo_root, target)
    route = str(policy.get("route") or "unreadable")
    reason = str(policy.get("reason") or "")
    if per_item_review:
        why = "review was requested with --pr"
    elif always:
        why = f"{REVIEW_SETTING}=true in .yoke/project.config"
    elif route == "review":
        why = reason
    else:
        return DeliveryRoute(False, f"direct push: {reason}")
    if policy.get("sign_in") in _REVIEW_SIGN_INS:
        return DeliveryRoute(True, f"review: {why} (through {policy['sign_in']})")
    return DeliveryRoute(
        True,
        f"review: {why}",
        refusal=(
            f"review_route_unavailable: landing on {target} goes to review ({why}), "
            "and no Yoke GitHub App, `gh` or `glab` sign-in here reaches this "
            "repository. Nothing changed. Install `gh` (GitHub) or `glab` (GitLab) "
            "and sign in, or merge it on the host yourself, then rerun "
            f"`{resume_command}`."
        ),
    )


__all__ = ["DeliveryRoute", "REVIEW_SETTING", "always_send_to_review", "resolve"]
