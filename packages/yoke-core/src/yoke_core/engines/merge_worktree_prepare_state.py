"""Dirty-state and setup helpers for merge-worktree preparation."""

from __future__ import annotations

from yoke_contracts.refusal_recovery import compose_refusal
from yoke_core.domain.public_item_target import public_item_target
from yoke_core.engines.merge_worktree_base import target_ref

from typing import Optional, Tuple

from yoke_core.api.service_client_structured_api_adapter import call_dispatcher
from yoke_core.domain.classify_dirty_files import (
    classify_dirty_files,
    is_yoke_managed_pattern,
)
from yoke_core.domain.merge_context import MergeContext, _matches_glob


def _parent():
    from yoke_core.engines import merge_worktree as _mw

    return _mw


def check_and_clean_root_dirty_state(ctx: MergeContext) -> Optional[Tuple[int, str]]:
    """Classify and handle dirty files in repo root. Returns (4, msg) if user files block."""
    mw = _parent()
    _print = mw._print
    _run_git = mw._run_git

    yoke_files, user_files = classify_dirty_files(
        repo_path=ctx.repo_root,
        exclude_worktrees=True,
    )
    if ctx.args.direct:
        # Committing them would move local main before the host accepts anything.
        yoke_files = []
    if not yoke_files and not user_files:
        return None

    if user_files:
        retry = (
            f"`{ctx.args.resume_command}`"
            if ctx.args.resume_command
            else "the merge command you ran"
        )
        _print("", err=True)
        _print(
            compose_refusal(
                "Error: Repo root has uncommitted user-authored files",
                recovery="Move the files listed below into the lane and commit "
                "them there, "
                "or commit or remove them where they belong. "
                f"Then rerun {retry}",
            ),
            err=True,
        )
        for uf in user_files:
            _print(f"  - {uf}", err=True)
        return (4, "user-authored files in repo root")

    if yoke_files:
        _print("Auto-committing Yoke-managed files before merge...", err=True)
        for sf in yoke_files:
            _run_git(["add", sf], cwd=ctx.repo_root)
        result = _run_git(
            [
                "commit",
                "-m",
                f"chore: auto-commit Yoke bookkeeping before merge [{ctx.args.branch}]",
            ],
            cwd=ctx.repo_root,
            capture=True,
        )
        if result.returncode != 0:
            _print("Error: Auto-commit of Yoke-managed files failed.", err=True)
            return (4, "auto-commit failed")
        _print("Auto-committed Yoke bookkeeping files.", err=True)

    return None


def prune_agent_worktrees(repo_root: str, target: str = "main") -> None:
    """Prune only DB-owned terminal work proven merged into ``target``."""
    from yoke_core.engines.merge_worktree_safe_prune import (
        prune_managed_worktrees,
    )

    mw = _parent()
    prune_managed_worktrees(
        repo_root=repo_root, target=target, run_git=mw._run_git, emit=mw._print
    )


def extract_generated_files(ctx: MergeContext) -> list[str]:
    """Extract generated files list from epic body for auto-resolve.

    The epic body renders through the transport-aware ``items.get.run`` read
    (``fields=["body"]``) so the hint resolves over an https control plane as
    well as a local Postgres connection; that read renders the on-demand body
    through the same ``render_body.build_body`` the local path used.
    """
    if not ctx.epic_id:
        return []

    try:
        resp = call_dispatcher(
            function_id="items.get.run",
            target=public_item_target(ctx.epic_id),
            payload={"fields": ["body"]},
        )
        if not resp.success:
            return []
        rendered = ((resp.result or {}).get("fields") or {}).get("body") or ""
        if not rendered:
            return []

        body = rendered
        generated = []
        in_section = False
        in_generated = False
        for line in body.splitlines():
            if line.startswith(f"## Worktree: {ctx.args.branch}"):
                in_section = True
                in_generated = False
            elif line.startswith("## Worktree: "):
                in_section = False
                in_generated = False
            elif line.startswith("## "):
                in_section = False
                in_generated = False
            elif "Generated files" in line and in_section:
                in_generated = True
            elif in_generated and "- " in line:
                gf = line.strip().lstrip("- ").strip()
                if gf:
                    generated.append(gf)

        return generated
    except Exception:  # noqa: BLE001 - generated-file hints are advisory.
        return []


def _pre_merge_integration(ctx: MergeContext) -> Optional[Tuple[int, str]]:
    """Bring worktree branch up to date with origin/target before merge."""
    mw = _parent()
    _print = mw._print
    _run_git = mw._run_git

    cwd = ctx.worktree_path
    base = target_ref(ctx)
    mb = _run_git(["merge-base", "HEAD", base], cwd=cwd, capture=True)
    if mb.returncode != 0 or not mb.stdout.strip():
        return

    behind = _run_git(
        ["rev-list", "--count", f"{mb.stdout.strip()}..{base}"],
        cwd=cwd,
        capture=True,
    )
    behind_count = (
        int(behind.stdout.strip())
        if behind.returncode == 0 and behind.stdout.strip()
        else 0
    )

    if behind_count <= 0:
        return

    _print(
        f"Integrating {base} into worktree branch ({behind_count} commit(s) behind)..."
    )
    merge_result = _run_git(["merge", base, "--no-edit"], cwd=cwd, capture=True)

    if merge_result.returncode != 0:
        # Try auto-resolving generated files only
        conflicts = _run_git(
            ["diff", "--name-only", "--diff-filter=U"], cwd=cwd, capture=True
        )
        if conflicts.stdout.strip():
            all_auto = True
            for cf in conflicts.stdout.strip().splitlines():
                if not _matches_glob(cf, ctx.yoke_gen_files):
                    all_auto = False
                    break
            if all_auto:
                for cf in conflicts.stdout.strip().splitlines():
                    _run_git(["checkout", "--theirs", cf], cwd=cwd, capture=True)
                    _run_git(["add", cf], cwd=cwd, capture=True)
                committed = _run_git(["commit", "--no-edit"], cwd=cwd, capture=True)
                if committed.returncode:
                    return _integration_refused(ctx, committed)
                _print("Pre-merge integration: auto-resolved generated file conflicts.")
            else:
                _run_git(["merge", "--abort"], cwd=cwd, capture=True)
                _print(
                    "Pre-merge integration: non-trivial conflicts, deferring to main merge flow."
                )
        else:
            return _integration_refused(ctx, merge_result)
    else:
        _print("Pre-merge integration: success.")


def _integration_refused(ctx: MergeContext, result) -> Tuple[int, str]:
    if ctx.direct_lane_open:
        _parent()._run_git(["merge", "--abort"], cwd=ctx.worktree_path, capture=True)
        message = (
            "merge_integration_refused: git integration or its commit hook refused: "
            f"{result.stderr or result.stdout}. Merge {target_ref(ctx)} on the lane "
            "branch, fix the named refusal, commit, re-verify, then rerun the merge."
        )
        _parent()._print(message, err=True)
        return (1, message)
    message = (
        "merge_integration_refused: git integration or its commit hook refused: "
        f"{result.stderr or result.stdout}. The engine's integration is preserved "
        f"in lane {ctx.worktree_path}; fix the named hook refusal, complete the pending merge "
        "commit, then retry merge-worktree."
    )
    _parent()._print(message, err=True)
    return (1, message)


def _stash_classify_gate(ctx: MergeContext) -> Optional[Tuple[int, str]]:
    """Safety stash and classify dirty state. Returns (4, msg) if user files at risk."""
    mw = _parent()
    _print = mw._print
    _run_git = mw._run_git

    cwd = ctx.worktree_path

    def refuse(result, operation):
        message = compose_refusal(
            f"merge_safety_copy_failed: {operation}: {result.stderr or result.stdout}",
            evaluated="no dirty files were changed",
            recovery="Commit the lane's work, then retry the item merge",
        )
        _print(message, err=True)
        return (4, message)

    status = _run_git(["status", "--porcelain"], cwd=cwd, capture=True)
    if status.returncode:
        return refuse(status, "read dirty state")
    if not status.stdout.strip():
        return None

    # create leaves the index, working tree and shared stash list untouched.
    created = _run_git(["stash", "create"], cwd=cwd, capture=True)
    if created.returncode:
        return refuse(created, "create tracked-work safety copy")
    safety_sha = created.stdout.strip()
    if safety_sha:
        stored = _run_git(
            ["stash", "store", "-m", f"yoke-pre-rebase-{ctx.args.branch}", safety_sha],
            cwd=cwd, capture=True,
        )
        if stored.returncode:
            return refuse(stored, f"retain safety copy {safety_sha}")

    # Classify
    dirty_tracked = _run_git(["diff", "--name-only"], cwd=cwd, capture=True)
    dirty_staged = _run_git(
        ["diff", "--cached", "--name-only"], cwd=cwd, capture=True
    )
    dirty_untracked = _run_git(
        ["ls-files", "--others", "--exclude-standard"], cwd=cwd, capture=True
    )

    for result in (dirty_tracked, dirty_staged, dirty_untracked):
        if result.returncode:
            return refuse(result, "classify dirty files")

    all_tracked = sorted(set(
        dirty_tracked.stdout.splitlines() + dirty_staged.stdout.splitlines()
    ))
    all_untracked = (
        dirty_untracked.stdout.strip().splitlines()
        if dirty_untracked.stdout.strip()
        else []
    )

    user_files = [
        f for f in all_tracked + all_untracked if not is_yoke_managed_pattern(f)
    ]

    if user_files:
        _print("", err=True)
        _print("Error: Worktree has dirty files that are NOT Yoke-managed.", err=True)
        for uf in user_files:
            _print(f"  - {uf}", err=True)
        if safety_sha:
            _print(
                f"Tracked work is safe in stash commit {safety_sha}; "
                f"restore with git stash apply {safety_sha}.", err=True,
            )
        _print("Untracked files remain in the lane; commit them before retrying.", err=True)
        return (4, "user-authored files at risk")

    # Discard yoke-managed tracked modifications
    yoke_tracked = [f for f in all_tracked if is_yoke_managed_pattern(f)]
    for sf in yoke_tracked:
        cleaned = _run_git(["checkout", "--", sf], cwd=cwd, capture=True)
        if cleaned.returncode:
            message = compose_refusal(
                f"merge_dirty_cleanup_failed: {sf}: {cleaned.stderr or cleaned.stdout}",
                evaluated=f"Safety copy: {safety_sha or 'no tracked changes'}",
                recovery="Inspect the lane, commit its work, then retry the item merge",
            )
            _print(message, err=True)
            return (4, message)

    return None
