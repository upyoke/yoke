"""Fail-closed cleanup for a completed item merge lane."""

from __future__ import annotations

from yoke_core.domain.public_item_target import public_item_target

import sys
from pathlib import Path

from yoke_contracts.public_ref import parse_public_item_ref

from yoke_core.api.service_client_structured_api_adapter import call_dispatcher
from yoke_core.domain.backlog_session_attribution import _current_session_id
from yoke_core.engines.branch_landed_evidence import (
    assess_branch_landed,
    delete_landed_branch,
)
from yoke_core.engines.merge_landed_lane_cleanup import prune_landed_lane
from yoke_core.engines.remote_branch_cleanup import delete_remote_branch_if_merged
from yoke_core.domain.project_identity_item_ref import item_ref_for_id
from yoke_core.domain.worktree_naming import candidate_worktree_names


def _parent():
    from yoke_core.engines import done_transition as _dt

    return _dt


def _has_foreign_claim(item_id: int | str) -> bool:
    """Treat another owner or an unreadable claim registry as active.

    Relays ``claims.work.holder_list`` (its item filter is the exact active
    item-claim query this gate used) so the read runs over an https control
    plane as well as a local Postgres connection. Cleanup must fail closed:
    a refused relay or a transport error reads as "a claim is active" (True),
    preserving the bare-connect ``except: return True`` behavior so a git
    prune never proceeds on an unreadable claim registry.
    """
    caller = _current_session_id()
    try:
        resp = call_dispatcher(
            function_id="claims.work.holder_list",
            target=public_item_target(item_id),
            payload={"public_ref": public_item_target(item_id).public_ref},
        )
    except Exception:  # noqa: BLE001 - cleanup must fail closed
        return True
    if not resp.success:
        return True
    holders = {
        str(holder.get("session_id") or "")
        for holder in (resp.result or {}).get("holders", [])
    }
    return bool(holders and (not caller or holders != {caller}))


def _branch_exists(project_repo: Path, branch: str) -> bool:
    result = _parent()._run_git(
        ["-C", str(project_repo), "rev-parse", "--verify", branch],
        capture=True,
    )
    return result.returncode == 0


def _branch_landed(project_repo: Path, branch: str, base_ref: str):
    """The shared landing proof, bound to this checkout."""
    return assess_branch_landed(
        lambda command: _parent()._run_git(
            ["-C", str(project_repo), *command], capture=True
        ),
        branch=branch,
        base=base_ref,
    )


def _delete_remote_for_lane(project_repo: Path, branch: str, base_branch: str) -> bool:
    """Prove and delete one remote via the shared leased helper."""
    result = delete_remote_branch_if_merged(
        run_git=lambda command: _parent()._run_git(
            ["-C", str(project_repo), *command],
            capture=True,
        ),
        branch=branch,
        target_branch=base_branch,
    )
    if result.status == "deleted":
        print(f"  Deleted merged remote branch: origin/{branch}")
    elif result.status == "preserved":
        print(f"  Preserving remote branch origin/{branch}: {result.reason}")
    return result.cleanup_complete


def _cleanup_stale_branches(
    item_id: int,
    lane_branch: str,
    project_repo: Path,
    base_branch: str = "main",
    authority_block: str = "",
) -> bool:
    """Run the shared proof-gated cleanup after status reaches ``done``."""
    print("\n=== Terminal lane cleanup ===")

    if authority_block:
        print(f"  Preserving merge lane: {authority_block}.")
        return False

    if lane_branch:
        valid_branch = _parent()._run_git(
            [
                "-C",
                str(project_repo),
                "check-ref-format",
                "--branch",
                lane_branch,
            ],
            capture=True,
        )
        if valid_branch.returncode != 0:
            print(
                "  Preserving merge lane: the recorded branch is not valid "
                f"({lane_branch!r})."
            )
            return False

    if not lane_branch:
        return True
    branch = lane_branch
    if not _branch_exists(project_repo, branch):
        return _delete_remote_for_lane(project_repo, branch, base_branch)

    def run_git(command, *, cwd=None, capture=True):
        return _parent()._run_git(["-C", str(project_repo), *command], capture=capture)

    try:
        preserved = prune_landed_lane(
            repo_root=str(project_repo),
            branch=branch,
            target=base_branch,
            item_id=item_id,
            run_git=run_git,
            emit=lambda message, **_kw: print(f"  {message}"),
        )
    except Exception as exc:  # noqa: BLE001 - terminal state is already committed
        print(f"  Preserving merge lane after an unexpected cleanup refusal: {exc}")
        return False
    for reason in preserved:
        print(
            f"  {item_ref_for_id(item_id)}, "
            f"path {project_repo / '.worktrees' / branch}: {reason}"
        )
    if (
        lane_branch.startswith("trial/")
        and not preserved
        and not _cleanup_trial_branches(project_repo, base_branch, item_id=item_id)
    ):
        return False
    return not preserved


def _trial_patterns(item_id: int) -> list[str] | None:
    """``trial/<name>`` for every name the item's lane could carry."""
    try:
        with _parent()._connect() as conn:
            names = candidate_worktree_names(conn, item_id)
    except Exception as exc:  # noqa: BLE001 - cleanup must fail closed
        print(f"  Preserving trial branches: lane names unreadable ({exc}).")
        return None
    return [f"trial/{name}" for name in sorted(names)]


def _cleanup_trial_branches(
    project_repo: Path, base_branch: str, item_id: int | None = None
) -> bool:
    """Delete only trial refs whose tips the base branch already retains.

    Landed-ness is judged against ``base_branch``, never ``HEAD``: the
    checkout may sit on someone else's branch, which proves nothing.

    With ``item_id`` the refs are that item's lane names; without it every
    ``trial/PREFIX-N`` ref in any project is a candidate, read by its ref.
    """
    patterns = ["trial/*"] if item_id is None else _trial_patterns(item_id)
    if patterns is None:
        return False
    if not patterns:
        return True
    branches = _parent()._run_git(
        ["-C", str(project_repo), "branch", "--list", *patterns],
        capture=True,
    )
    complete = branches.returncode == 0
    for line in (branches.stdout or "").splitlines():
        ref = line.strip().lstrip("* ")
        trial_item = item_id
        if trial_item is None:
            name = ref.removeprefix("trial/")
            if name == ref or parse_public_item_ref(name)[0] is None:
                continue
            trial_item = name
        try:
            from yoke_core.engines.done_transition_item_context import (
                load_done_item_context_over_transport,
            )

            context = load_done_item_context_over_transport(trial_item)
        except (RuntimeError, ValueError) as exc:
            print(f"  Preserving trial branch {ref}: its item is unreadable ({exc}).")
            complete = False
            continue
        if (
            context is None
            or context.stage_id not in context.workflow.terminal_stage_ids
        ):
            complete = False
            continue
        if _has_foreign_claim(trial_item):
            complete = False
            continue
        landed = _branch_landed(project_repo, ref, base_branch)
        if not landed.landed:
            print(f"  Preserving trial branch {ref} {landed.reason}")
            complete = False
            continue
        refusal = delete_landed_branch(
            lambda command: _parent()._run_git(
                ["-C", str(project_repo), *command], capture=True
            ),
            branch=ref,
            evidence=landed,
        )
        if refusal:
            complete = False
            print(f"  WARNING: {refusal}", file=sys.stderr)
    return complete


__all__ = [
    "_cleanup_stale_branches",
    "_cleanup_trial_branches",
    "_has_foreign_claim",
]
