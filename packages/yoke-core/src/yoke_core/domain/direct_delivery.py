"""Push a lane's checked merge and classify the host's answer.

Direct delivery never changes the developer's local branches before the host
accepts the result. The merge engine builds and checks the candidate on the
lane's detached HEAD (:mod:`yoke_core.domain.direct_lane_merge`); only that
commit is pushed, as ``SHA:refs/heads/<target>``. The local default branch and
the lane branch move afterwards, by fast-forward, and only when the push was
accepted.

A push comes back one of three ways that need different answers:

* accepted;
* the target moved (a concurrent landing). Git says ``[rejected]`` when the
  host already advertised the new tip. When the target moves during the push
  the host loses its own ref lock instead, which Git reports as ``[remote
  rejected]``; that counts as moved only when the host's tip, read again, is
  no longer the base. This push changed nothing, so the caller may refresh
  and retry;
* any other ``[remote rejected]``: the host refused the update (a protected
  branch, a push rule, a hook). The server's own message is the answer;
  nothing changed, and the person chooses review, ``gh``/``glab`` or a
  manual merge. Yoke does not switch routes on its own and remembers
  nothing about the refusal.

A checkout without a remote has no host to ask: its local target is the
published branch, so the candidate is applied there by fast-forward.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from yoke_core.domain import standalone_item_merge_git as git

DELIVERED = "delivered"
MOVED = "moved"
REFUSED = "refused"
FAILED = "failed"

# How the merge engine reports direct delivery to the standalone boundary:
# a target that moved under the push (retryable) and a host refusal.
TARGET_MOVED_EXIT_CODE = 7
PUSH_REFUSED_EXIT_CODE = 8
BASE_MARKER = "YOKE_DELIVERY_BASE="
# The exact commit the host accepted: close-out records and checks this one.
DELIVERED_MARKER = "YOKE_DELIVERED_SHA="

# How a host's Git words a ref update that lost its compare-and-swap.
_REF_LOCK_FAILURES = (
    "cannot lock ref",
    "failed to update ref",
    "incorrect old value provided",
)


@dataclass(frozen=True)
class Delivery:
    """One step's answer: what happened, the commit, and what to say."""

    status: str
    sha: str = ""
    base: str = ""
    message: str = ""


def _server_message(stderr: str) -> str:
    """The host's own lines (``remote: ...``), in the order it sent them."""
    lines = [
        line.split(":", 1)[1].strip()
        for line in (stderr or "").splitlines()
        if line.startswith("remote:") and line.split(":", 1)[1].strip()
    ]
    return "\n".join(lines)


def _lost_ref_lock(repo_root: str, *, target: str, base: str, answer: str) -> bool:
    """Whether a remote rejection is a ref-lock failure on a target that moved."""
    if not any(phrase in answer for phrase in _REF_LOCK_FAILURES):
        return False
    tip = git.remote_head_of(repo_root, target)
    return bool(tip) and tip != base


def push(repo_root: str, *, target: str, candidate: str, base: str) -> Delivery:
    """Offer ``candidate`` as ``target``'s new tip and classify the answer."""
    ref = f"refs/heads/{target}"
    pushed = git._git(repo_root, "push", "--porcelain", "origin", f"{candidate}:{ref}")
    if pushed.returncode == 0:
        return Delivery(DELIVERED, sha=candidate, base=base)
    status = ""
    for line in (pushed.stdout or "").splitlines():
        flag, _, rest = line.partition("\t")
        if flag == "!" and ref in rest:
            status = rest
            break
    server = _server_message(pushed.stderr or "")
    if "[remote rejected]" in status:
        reason = status.split("[remote rejected]", 1)[1].strip().strip("()")
        if _lost_ref_lock(
            repo_root, target=target, base=base, answer=f"{reason}\n{server}"
        ):
            return Delivery(MOVED, base=base, message=server or status.strip())
        return Delivery(REFUSED, base=base, message=server or reason or status)
    if "[rejected]" in status:
        return Delivery(MOVED, base=base, message=status.strip())
    if git.remote_head_of(repo_root, target) == candidate:
        # The host took it and the answer was lost on the way back.
        return Delivery(DELIVERED, sha=candidate, base=base)
    detail = (pushed.stderr or pushed.stdout or "").strip() or f"exit {pushed.returncode}"
    return Delivery(FAILED, base=base, message=detail)


def apply_locally(repo_root: str, *, target: str, candidate: str, base: str) -> Delivery:
    """Fast-forward a remote-less checkout's ``target`` to ``candidate``."""
    listing = git.git_out(repo_root, "worktree", "list", "--porcelain")
    for record in listing.split("\n\n"):
        lines = record.splitlines()
        if f"branch refs/heads/{target}" in lines:
            checkout = lines[0].removeprefix("worktree ")
            merged = git._git(checkout, "merge", "--ff-only", candidate)
            if merged.returncode == 0:
                return Delivery(DELIVERED, sha=candidate, base=base)
            detail = (merged.stderr or merged.stdout or "").strip()
            return Delivery(
                FAILED, base=base,
                message=f"cannot fast-forward {target} in {checkout}: {detail}",
            )
    moved = git._git(repo_root, "update-ref", f"refs/heads/{target}", candidate, base)
    if moved.returncode == 0:
        return Delivery(DELIVERED, sha=candidate, base=base)
    detail = (moved.stderr or moved.stdout or "").strip()
    return Delivery(FAILED, base=base, message=f"cannot move {target}: {detail}")


def engine_line(output: str, label: str) -> str:
    """The engine's last stdout line starting with ``label``; empty if none."""
    lines = [line for line in (output or "").splitlines() if line.startswith(label)]
    return lines[-1] if lines else ""


def delivered_sha(output: str) -> str:
    """The commit direct delivery landed; empty when this run delivered none."""
    return engine_line(output, DELIVERED_MARKER).removeprefix(DELIVERED_MARKER).strip()


# Every refusal the engine's direct delivery prints, each on stdout.
REFUSAL_LABELS = (
    "direct_push_refused:",
    "direct_push_failed:",
    "direct_fetch_failed:",
    "merge_target_moved:",
    "merge_local_apply_failed:",
)


# A review landing's refusals all carry a ``review_*`` label, and a detached
# lane's a ``direct_lane_*`` one.
_PREFIXED_LABEL = re.compile(r"(?m)^(?:review|direct_lane)_[a-z_]+:")


def delivery_refusal(output: str) -> str:
    """The engine's last delivery refusal block, server lines included; empty if none."""
    text = output or ""
    prefixed = [match.start() for match in _PREFIXED_LABEL.finditer(text)]
    start = max([text.rfind(label) for label in REFUSAL_LABELS] + prefixed[-1:])
    if start < 0:
        return ""
    return text[start:].split("\nYOKE_REPO_ROOT=", 1)[0].strip()


__all__ = [
    "BASE_MARKER",
    "DELIVERED_MARKER",
    "PUSH_REFUSED_EXIT_CODE",
    "REFUSAL_LABELS",
    "TARGET_MOVED_EXIT_CODE",
    "delivered_sha",
    "delivery_refusal",
    "engine_line",
    "DELIVERED",
    "Delivery",
    "FAILED",
    "MOVED",
    "REFUSED",
    "apply_locally",
    "push",
]
