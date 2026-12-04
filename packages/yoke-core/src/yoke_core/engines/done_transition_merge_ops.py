"""Merge and cleanup operations for done-transition."""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path
from typing import Optional, Tuple


def _parent():
    from yoke_core.engines import done_transition as _dt

    return _dt


def _pre_merge_commit(repo_root: Path, *, retry: str) -> str:
    """Commit dirty Yoke-managed files before the merge; return a refusal.

    The commit names its own paths, and refuses when anything else is
    staged, so it never takes someone else's work along with it.
    """
    from yoke_core.domain.bookkeeping_commit import commit_only, dirty_paths
    from yoke_core.domain.classify_dirty_files import is_yoke_managed_pattern

    yoke_files = [
        path for path in dirty_paths(str(repo_root)) if is_yoke_managed_pattern(path)
    ]
    outcome = commit_only(
        str(repo_root),
        yoke_files,
        "chore: auto-commit Yoke bookkeeping before merge",
        retry=retry,
    )
    if outcome.committed:
        print("Pre-merge commit: Yoke-managed files committed.")
    return outcome.refusal


def _do_merge(
    item_id: int,
    lane_branch: str,
    base_branch: str,
    task_parent_ref: str,
    project_repo: Path,
    item_project: str,
    *,
    public_ref: Optional[str] = None,
) -> Tuple[int, str, bool]:
    """Execute merge-worktree. Returns (exit_code, output, merge_ran)."""
    actual_branch = lane_branch
    wt_dir = project_repo / ".worktrees" / lane_branch
    if lane_branch and wt_dir.is_dir():
        br = _parent()._run_git(
            ["-C", str(wt_dir), "branch", "--show-current"], capture=True
        )
        actual = (br.stdout or "").strip()
        if actual and actual != lane_branch:
            from yoke_contracts.public_ref import unresolved_item_ref

            ref = public_ref or unresolved_item_ref()
            print(f"Warning: branch mismatch for {ref}", file=sys.stderr)
            print(f"  Stored:  {lane_branch}", file=sys.stderr)
            print(f"  Actual:  {actual}", file=sys.stderr)
            print("  Using actual branch for merge.", file=sys.stderr)
            actual_branch = actual

    print(f"\n--- Merging branch: {actual_branch} -> {base_branch} ---")
    from yoke_core.engines.merge_worktree import MergeArgs, run as merge_run

    # A branch with no epic lane is a standalone item merge, and every one of
    # those routes through the same boundary so the merge lock, telemetry, and
    # merged_at stamp land the same way regardless of caller. The boundary
    # itself is selected per project: a merge-queue capability lands the
    # branch through the queue, everything else keeps the local engine.
    if not task_parent_ref:
        from yoke_core.domain.merge_queue_route_selection import (
            route_standalone_landing,
        )

        outcome = route_standalone_landing(
            item_id=item_id,
            branch=actual_branch,
            target=base_branch,
            repo_root=str(project_repo),
            project=item_project,
            public_ref=public_ref or "",
            local_merge=False,
        )
        for warning in outcome.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
        if outcome.ok and outcome.landing_pending is True:
            # Armed or in review is not landed: origin lacks the merge, so
            # Done must not mark the item done, close out, or prune the lane.
            from yoke_core.domain.merge_queue_landing_wait import (
                RECOVERABLE_QUEUE_EXIT_CODE,
            )

            ref = public_ref or actual_branch
            request = f"request {outcome.pr_num}" if outcome.pr_num else "the request"
            pending = (
                f"landing_pending: {request} for {actual_branch} has not landed "
                f"on {base_branch} yet. Wait for the landing notice, then re-run "
                f"`yoke merge item {ref}` to finish the done transition."
            )
            output = f"{outcome.output}\n{pending}" if outcome.output else pending
            return RECOVERABLE_QUEUE_EXIT_CODE, output, False
        return outcome.exit_code, outcome.output, outcome.ok

    # Capture merge output for YOKE_REPO_ROOT parsing by the re-verify step.
    captured = io.StringIO()
    saved_stdout = sys.stdout
    sys.stdout = _parent()._Tee(saved_stdout, captured)
    try:
        merge_args = MergeArgs(
            branch=actual_branch,
            target=base_branch,
            epic_ref=task_parent_ref,
            local_merge=False,
            force_lock=False,
            keep_remote=False,
            skip_simulation=False,
        )
        rc = merge_run(merge_args)
    finally:
        sys.stdout = saved_stdout
    return rc, captured.getvalue(), rc == 0


def _verify_cwd_after_merge(
    merge_ran: bool, merge_output: str, project_repo: Path, base_branch: str
) -> Optional[Path]:
    """Re-verify CWD after merge (step 5). Returns updated repo root or None on error."""
    from yoke_contracts.refusal_recovery import compose_refusal
    from yoke_core.engines.done_transition_gates import _resolve_repo_root

    print("\n=== Step 5: Re-verify CWD ===")
    if merge_ran:
        # Parse YOKE_REPO_ROOT from merge output
        for line in (merge_output or "").split("\n"):
            if line.startswith("YOKE_REPO_ROOT="):
                parsed = line.split("=", 1)[1].strip()
                if parsed and Path(parsed).is_dir():
                    os.chdir(parsed)
                    break
        else:
            root = _resolve_repo_root()
            if root:
                os.chdir(root)
    cwd = Path.cwd()
    if "/.worktrees/" in str(cwd):
        print(
            "Error: CWD is inside a worktree after merge. Cannot continue.",
            file=sys.stderr,
        )
        return None
    print(f"CWD verified: {cwd}")

    br = _parent()._run_git(
        ["-C", str(project_repo), "rev-parse", "--abbrev-ref", "HEAD"], capture=True
    )
    current = (br.stdout or "").strip()
    if not current or current in (base_branch, "HEAD"):
        print(f"Branch verified: {current}")
        return cwd
    print(f"Main repo is on branch '{current}', not '{base_branch}'. Switching.")
    # No stash: changes in the checkout belong to whoever made them. Git
    # carries them across the switch or refuses it, and a refusal stops here.
    co = _parent()._run_git(
        ["-C", str(project_repo), "checkout", base_branch], capture=True
    )
    if co.returncode != 0:
        detail = (co.stderr or co.stdout or "").strip() or f"exit {co.returncode}"
        print(
            compose_refusal(
                f"Error: could not switch {project_repo} from '{current}' to "
                f"'{base_branch}': {detail}",
                recovery="Commit or move the changes git names on "
                f"'{current}', run `git -C {project_repo} checkout {base_branch}`, "
                "then rerun the done transition",
            ),
            file=sys.stderr,
        )
        return None
    print(f"Switched to {base_branch}.")
    return cwd


_SCHEMA_GATE_PREFIXES = (
    "runtime/api/domain/schema",
    "runtime/api/domain/shepherd",
    "runtime/api/domain/migration",
)


def _schema_gate(*, merge_ran: bool = True, project_repo: Path | None = None) -> None:
    """Post-merge schema refresh (step 5a).

    Over an https control plane the server owns and converges its own
    schema on boot; there is no local DB to re-converge and re-converging
    the server's schema from the client is neither possible nor correct, so
    the schema refresh is skipped. On a local Postgres
    connection the merge just updated the schema source on disk, so the
    local DB is re-converged in-process exactly as before.
    """
    from yoke_core.domain import schema as _schema_domain
    from yoke_core.domain.worktree_create_db import item_worktree_authority_is_https

    print("\n=== Step 5a: Schema gate ===")
    if not _schema_gate_needed(merge_ran, project_repo):
        print("[schema-gate] schema current - skipping refresh.")
        return
    if item_worktree_authority_is_https():
        print(
            "[schema-gate] Skipping schema refresh over https "
            "(server owns its own schema)."
        )
        return
    print("[schema-gate] Running schema refresh...")
    try:
        _schema_domain.cmd_init()
        print("[schema-gate] schema.cmd_init: ok")
    except Exception as exc:
        print(f"[schema-gate] schema.cmd_init: Warning: failed (non-fatal): {exc}")
    print("[schema-gate] Schema refresh complete.")


def _schema_gate_needed(merge_ran: bool, project_repo: Path | None) -> bool:
    if os.environ.get("YOKE_SCHEMA_GATE_FORCE") == "1":
        return True
    if not merge_ran:
        return False
    repo = project_repo or _parent()._resolve_repo_root()
    changed = _parent()._run_git(
        [
            "-C",
            str(repo),
            "diff-tree",
            "--no-commit-id",
            "--name-only",
            "-r",
            "-m",
            "HEAD",
        ],
        capture=True,
    )
    if changed.returncode != 0:
        return True
    paths = (line.strip() for line in (changed.stdout or "").splitlines())
    return any(path.startswith(_SCHEMA_GATE_PREFIXES) for path in paths if path)


def _handle_already_done(
    item_id: int,
    project_repo: Path,
    result,
    result_file: str,
    *,
    public_ref: Optional[str] = None,
) -> int:
    """Handle already-completed items with a tiny idempotent fast path."""
    from yoke_contracts.public_ref import unresolved_item_ref

    ref = public_ref or unresolved_item_ref()
    print(
        f"Pre-flight: {ref} is already completed (status={result.old_status}, worktree cleared)."
    )
    print("No cleanup or discovery work needed on idempotent re-run.")
    result.already_completed = True
    result.new_status = result.old_status
    result.write(result_file)
    print(f"RESULT_FILE={result_file}")
    return 0
