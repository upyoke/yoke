"""Worktree health check — uncommitted, stale, and stranded lanes.

HC-worktree-health inspects every worktree, local branch and item lane.
The ``item_worktrees`` registry supplies ownership. Terminal lanes still on
disk report the cleanup proof that preserved them, with an operator-first
summary ahead of each lane's detail.

Lane reads run on the checkout machine, with ownership served through
``doctor_worktree_lane_authority``. Unreadable ownership reports N/A. Independent
residue reads overlap under the shared deadline; every lane remains checked.
Terminal lanes are proved by ``doctor_worktree_terminal_lanes`` against one
batched authority read and reported; the standing relay's periodic lane
sweep removes the ones proved finished, so ``--fix`` retires no item lane.

Detached self-deploy driver trees are checked against their run status and
retired under ``--fix`` once the run is over. Open items' landed lanes are
listed apart while they await release close-out. A lane a dead merge left
detached is reported, and ``--fix`` puts it back; a running merge's is not.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from yoke_core.engines.worktree_maintenance import landed_lanes_note
from yoke_core.engines.deploy_run_worktree_naming import run_id_for_driver_worktree
from yoke_core.engines.deploy_run_worktree_retirement import (
    assess_deploy_run_worktrees,
    retire_terminal_deploy_run_worktrees,
)
from yoke_core.engines.doctor_worktree_lane_authority import LaneRow, lane_inventory
from yoke_core.engines.git_worktree_registry import parse_worktree_porcelain
from yoke_core.engines.doctor_worktree_terminal_lanes import (
    DEPLOY_RUN_CATEGORY,
    TerminalLaneAssessor,
    stranded_category,
    stranded_summary,
)
from yoke_core.engines.worktree_removal import finish_tombstones, tombstones
from yoke_core.engines.worktree_stray_folder_prune import assess_stray_folders
from yoke_core.engines.doctor_hc_unowned_branches import (
    default_branch,
    unowned_branch_issues,
)
from yoke_core.engines.merge_worktree_cleanliness import assess_lane_residue
from yoke_core.engines.merge_worktree_direct_lane import interrupted_lane

import yoke_core.engines.doctor_report as _base

from yoke_core.engines.doctor_report import (
    DoctorArgs,
    RecordCollector,
)
from yoke_core.engines.doctor_parallel_reads import bounded_read_map

_DEPLOY_RUN_RETIRABLE_LABEL = (
    "verified-safe; this check's --fix retires it, as does the relay's lane sweep"
)
_SWEEP_READY_LABEL = "verified-safe; the relay's periodic lane sweep removes it"


def _git_for_repo(repo_root: str):
    def run(command, *, cwd=None, capture=True):
        return _base._run(["git", "-C", repo_root, *command])

    return run


def _worktree_entries(porcelain: str) -> List[dict]:
    """Registered worktrees with their branch and git's lock note, if any.

    A detached checkout is ``detached@<commit>`` from the shared porcelain
    reader. An empty branch means the record named neither, not a detached HEAD.
    """
    entries: List[dict] = []
    for parsed in parse_worktree_porcelain(porcelain):
        entry = {"path": parsed.path, "branch": parsed.branch}
        if parsed.lock_reason is not None:
            entry["locked"] = parsed.lock_reason or "no reason recorded"
        entries.append(entry)
    return entries


def hc_worktree_health(_conn, args: DoctorArgs, rec: RecordCollector) -> None:
    """HC-worktree-health: Worktree health (ownership reads relay)."""
    issues: List[str] = []
    fixed: List[str] = []
    stranded: Dict[str, List[str]] = {}

    r = _base._run(["git", "worktree", "list", "--porcelain"])
    if r.returncode != 0:
        rec.record("HC-worktree-health", "Worktree health", "PASS", "")
        return
    entries = _worktree_entries(r.stdout)
    repo_root = _base._resolve_repo_root()

    lanes = lane_inventory(args.project)
    if lanes is None:
        rec.record(
            "HC-worktree-health",
            "Worktree health",
            "N/A",
            f"reads the {args.project} lane registry; this control plane did "
            "not serve item_worktrees.inventory, so lane ownership cannot be "
            "proven from here",
        )
        return
    by_branch: Dict[str, List[LaneRow]] = {}
    by_path: Dict[str, List[LaneRow]] = {}
    for lane in lanes:
        by_branch.setdefault(lane.branch, []).append(lane)
        if lane.path:
            by_path.setdefault(lane.path, []).append(lane)

    # Enumerate once rather than launching Git for every historical lane row.
    branch_refs = _base._run(
        ["git", "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads"]
    )
    if branch_refs.returncode:
        rec.record(
            "HC-worktree-health",
            "Worktree health",
            "FAIL",
            "Local branch inventory unreadable; retry after Git recovers.",
        )
        return
    local_branches = set(branch_refs.stdout.splitlines())
    live_branches = {entry.get("branch", "") for entry in entries}

    def root_for(path: str) -> str:
        return str(repo_root or Path(path).parents[1])

    # Detached deploy drivers are answered from their run status below.
    lane_entries = [
        e
        for e in entries
        if e.get("branch") not in ("main", "master")
        and e.get("path")
        and not run_id_for_driver_worktree(Path(e["path"]), Path(root_for(e["path"])))
    ]

    def terminal_owners(entry: dict) -> List[LaneRow]:
        owners = {
            lane.public_ref: lane
            for lane in [
                *by_branch.get(entry.get("branch", ""), []),
                *by_path.get(entry["path"], []),
            ]
        }
        return [lane for lane in owners.values() if lane.terminal]

    stale_branches = [
        lane
        for lane in lanes
        if repo_root
        and lane.terminal
        and lane.branch in local_branches
        and lane.branch not in live_branches
    ]
    paths = [e["path"] for e in lane_entries if Path(e["path"]).is_dir()]

    def read_residue(path):
        return assess_lane_residue(_git_for_repo(root_for(path)), path)

    residues = dict(zip(paths, bounded_read_map(read_residue, paths)))
    assessor = TerminalLaneAssessor(
        [
            *(
                (entry.get("branch", ""), entry["path"])
                for entry in lane_entries
                if terminal_owners(entry)
            ),
            *((lane.branch, lane.path) for lane in stale_branches),
        ],
        git_for_repo=_git_for_repo,
        residues=residues,
        checkouts=entries,
    )
    if assessor.authority_failure:
        issues.append(
            "- Cleanup authority unreadable: merge.prune.authority_verdicts did "
            f"not answer ({assessor.authority_failure}), so every terminal lane "
            "is preserved; rerun this check once the control plane answers it"
        )

    for path in paths:
        repaired, problem = interrupted_lane(path, fix=args.fix)
        if repaired:
            fixed.append(f"- Fixed: {repaired}")
        if problem:
            issues.append(f"- Interrupted merge: {problem}")

    for entry in lane_entries:
        wt_path = entry["path"]
        branch = entry.get("branch", "")
        root = root_for(wt_path)

        # Ignored files are disposable; tracked changes and untracked,
        # non-ignored files are lane content.
        residue = None
        if Path(wt_path).is_dir():
            residue = residues.get(wt_path) or read_residue(wt_path)
            if not residue.disposable:
                issues.append(
                    f"- Worktree {branch} at {wt_path} holds content cleanup "
                    f"preserves ({residue.reason})"
                )

        # Check terminal ownership through the universal registry.
        for owner in terminal_owners(entry):
            public_ref = owner.public_ref
            assessment = assessor.assess(
                root=root, branch=branch, path=wt_path, target=owner.target_branch
            )
            category, detail = stranded_category(entry, residue, assessment)
            label = assessment.reason
            if category == "sweep-ready":
                label = _SWEEP_READY_LABEL
            elif category in ("locked", "dirty"):
                label = f"worktree is {category} ({detail})"
            stranded.setdefault(category, []).append(
                f"{public_ref}: {detail}" if detail else public_ref
            )
            issues.append(
                f"- Terminal-item lane: {branch} at {wt_path} — {public_ref} is {owner.status}; {label}"
            )

    # An interrupted removal leaves an unregistered tombstone; --fix finishes it.
    if repo_root:
        leftovers = tombstones(repo_root)
        results = finish_tombstones(repo_root) if args.fix else []
        for leftover, result in zip(leftovers, results):
            if result.removed and not result.reason:
                fixed.append(f"- Fixed: finished interrupted removal {leftover}")
            else:
                issues.append(f"- Interrupted removal not finished: {result.reason}")
        for leftover in leftovers[len(results) :]:
            issues.append(
                f"- Interrupted removal left tombstone {leftover}; --fix finishes it"
            )

    # Self-deploy driver trees, answered from their run's status rather than
    # from an owning item. Without --fix nothing here touches the tree; a run
    # still going is not reported at all, because its pin is in use.
    if repo_root:
        sweep = (
            retire_terminal_deploy_run_worktrees
            if args.fix
            else assess_deploy_run_worktrees
        )
        for lane in sweep(
            repo_root=str(repo_root), run_git=_git_for_repo(str(repo_root))
        ):
            if lane.retired:
                fixed.append(
                    f"- Fixed: retired finished deploy-run worktree "
                    f"{lane.path} — {lane.run_id}"
                )
                continue
            if lane.run_is_open:
                continue
            stranded.setdefault(DEPLOY_RUN_CATEGORY, []).append(lane.run_id)
            issues.append(
                f"- Finished deploy-run worktree: {lane.path} — {lane.run_id}; "
                + (lane.reason or _DEPLOY_RUN_RETIRABLE_LABEL)
            )

    # Folders under the managed roots that git no longer registers. The
    # relay's lane sweep removes the ones holding only ignored files.
    for stray in (
        (assess_stray_folders(repo_root, _git_for_repo(str(repo_root))) or [])
        if repo_root
        else []
    ):
        for owner in by_path.get(str(stray.path), []):
            if owner.terminal:
                stranded.setdefault("unregistered directory", []).append(
                    owner.public_ref
                )
        issues.append(
            f"- Unregistered worktree folder: {stray.path} — "
            + (
                f"kept: holds {stray.first_unignored}, which the checkout does not ignore"
                if stray.first_unignored
                else stray.reason or _SWEEP_READY_LABEL
            )
        )
    if repo_root:
        issues.extend(
            unowned_branch_issues(
                str(repo_root),
                local_branches=local_branches,
                owned_branches=by_branch,
                checked_out=live_branches,
                default_branch=default_branch(str(repo_root)),
            )
        )

    for lane in stale_branches:
        branch = lane.branch
        assessment = assessor.assess(
            root=str(repo_root),
            branch=branch,
            path=lane.path,
            target=lane.target_branch,
        )
        issues.append(
            f"- Stale local branch: {branch} — {lane.public_ref}; "
            f"{assessment.reason or _SWEEP_READY_LABEL}"
        )

    # Terminal updates release operational lanes but retain audit history.
    for lane in lanes:
        if lane.terminal and lane.state == "active":
            issues.append(
                f"- Active worktree lane on terminal item: {lane.public_ref} "
                f"has branch='{lane.branch}' "
                "(release the lane while preserving its audit record)"
            )

    if stranded:
        issues.insert(0, stranded_summary(stranded))
    open_lanes = [
        (Path(e["path"]).name, e.get("branch", ""), owner.target_branch)
        for e in lane_entries
        for owner in by_branch.get(e.get("branch", ""), [])[:1]
        if not owner.terminal
    ]
    checkout = str(repo_root or "")
    note = landed_lanes_note(_git_for_repo(checkout), checkout, open_lanes)
    detail = "\n".join(line for line in (*fixed, *issues, note) if line)
    status = "WARN" if issues else "PASS"
    rec.record("HC-worktree-health", "Worktree health", status, detail)
