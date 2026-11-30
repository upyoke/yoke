"""CI-routed post-rebase verification for the merge boundary.

When the candidate tree differs from covering QA evidence and the project
declares a ``ci_workflow_file`` capability, the merge gate pushes the
integrated candidate to the item lane, adopts or attaches to a run of that
workflow already on the exact candidate commit if it succeeded or is running,
and otherwise dispatches a fresh run, records a durable wait so a worker whose turn ends mid-poll
is still woken with the verdict, waits for the conclusion, asserts the
CI-reported head matches the candidate tree, and records a ``qa_runs`` row
so a later same-tree attempt can skip.

Dispatching, polling, and reading the run's head all reach GitHub through
the control plane that holds the project's App authority. None of them
resolve credentials on this machine: the App private key lives server-side,
so a client that tries to mint its own token fails on exactly the machines
whose control plane is remote.

Routing frees the local machine and the machine-wide admission slot; wall
clock while holding the merge lock is comparable to a local run (CI is
often a few minutes longer). Pass ``--local-verification`` for deliberate
offline local execution — never a silent fallback when CI is unreachable.
"""

from __future__ import annotations

from yoke_core.domain.public_item_target import public_item_target

import json
import time
from pathlib import Path
from typing import Optional, Tuple

from yoke_core.api.service_client_structured_api_adapter import call_dispatcher
from yoke_core.domain import (
    merge_ci_verification_wait,
    qa_case_ci_candidate_inputs,
    qa_case_ci_covering_run,
    qa_case_ci_lane,
    verification_tree_binding,
)
from yoke_core.domain.project_ci_workflow import project_ci_workflow_file
from yoke_core.domain.qa_case_ci_conclusion import (
    conclusion_from_poll,
    failure_verdict,
)
from yoke_core.domain.qa_case_execution import QaCaseExecutionError
from yoke_core.domain.merge_context import MergeContext
from yoke_core.engines.merge_worktree_direct_lane import publish_ref
from yoke_core.engines.merge_worktree_tests_ci_head import (
    covered_head_sha as _covered_head_sha,
)

DEFAULT_MERGE_CI_TIMEOUT_SECONDS = 5400


def _parent():
    from yoke_core.engines import merge_worktree as _mw

    return _mw


def _should_route_ci(ctx: MergeContext) -> bool:
    """True when CI routing applies (declared workflow, no local override)."""
    args = getattr(ctx, "args", None)
    if getattr(args, "local_verification", False):
        return False
    project = getattr(ctx, "project", None)
    if not project:
        return False
    return bool(project_ci_workflow_file(str(project)))


def _record_ci_run(
    ctx: MergeContext,
    *,
    scope: str,
    command: str,
    workflow: str,
    verdict: str,
    raw_result: str,
    duration_ms: int,
) -> Optional[int]:
    item_id_raw = getattr(ctx, "public_ref", None) or getattr(ctx, "item_id", None)
    if not item_id_raw:
        return None
    item_id = str(item_id_raw)
    resp = call_dispatcher(
        function_id="merge.tests.record_post_rebase_ci_run",
        target=public_item_target(item_id),
        payload={
            "scope": scope,
            "command": command,
            "workflow": workflow,
            "verdict": verdict,
            "raw_result": raw_result,
            "duration_ms": duration_ms,
            "performed_by": "ci_run",
        },
    )
    if not resp.success:
        code = (resp.error.code if resp.error else "unknown") or "unknown"
        message = (resp.error.message if resp.error else "") or ""
        raise RuntimeError(
            f"merge-gate CI evidence recording failed ({code}): {message}"
        )
    result = resp.result or {}
    return int(result["qa_run_id"]) if result.get("qa_run_id") is not None else None


def run_ci_verification(
    ctx: MergeContext,
    *,
    scope: str,
    command: str,
) -> Optional[Tuple[int, str]]:
    """Push the candidate, run project CI, record evidence. None on success."""
    mw = _parent()
    _print = mw._print
    cwd = Path(ctx.worktree_path)
    project = str(ctx.project or "")
    workflow = project_ci_workflow_file(project)
    if not workflow:
        _print(
            "Error: CI verification selected but project has no declared "
            "ci_workflow_file capability.",
            err=True,
        )
        return (1, "ci workflow undeclared")

    branch = str(getattr(ctx.args, "branch", "") or "").strip()
    if not branch:
        _print("Error: merge CI verification requires a named lane branch.", err=True)
        return (1, "ci lane branch missing")

    tree = verification_tree_binding.resolve_tree_identity(cwd)
    if tree is None or not tree.head_sha:
        _print(
            "Error: could not resolve candidate tree identity for CI verification.",
            err=True,
        )
        return (1, "ci tree identity unavailable")

    # The candidate this proof must build against is the one the item's own
    # QA case named, so the merge boundary re-reads it rather than inventing
    # a second source of truth for the same fact.
    try:
        workflow_inputs = qa_case_ci_candidate_inputs.item_inputs(
            item_id=str(getattr(ctx, "public_ref", None) or ctx.item_id),
            workflow=workflow,
        )
    except (QaCaseExecutionError, TypeError, ValueError) as exc:
        _print(
            f"Error: could not resolve the candidate inputs this {workflow} "
            f"proof must carry: {exc}",
            err=True,
        )
        return (1, "ci candidate inputs unresolved")

    _print("")
    _print(
        f"[phase:tests] routing registered verification ({scope}) to CI "
        f"({workflow}); frees local admission slot — wall-clock while holding "
        "the merge lock is comparable to a local run"
    )
    started = time.monotonic()
    ci_run_id = ""
    ci_run_source = qa_case_ci_covering_run.DISPATCHED
    known_conclusion = ""
    repo = ""
    try:
        repo = qa_case_ci_lane.repo_slug(cwd)
        qa_case_ci_lane.push_lane(
            cwd, branch, project=project, target=ctx.args.target,
            source_ref=publish_ref(ctx, tree.head_sha),
        )
        # Every GitHub call the gate makes stays inside this block: dispatch,
        # polling, and the head-sha read all need the same server-held App
        # authority, and one of them resolving credentials on its own is how
        # the gate broke on a machine whose control plane is remote.
        with qa_case_ci_lane.github_actions_authority():
            # Reuse running proof or a binding verdict on this exact commit.
            # Failed tests stay red until the inputs change.
            existing = qa_case_ci_covering_run.find_run_for_tree(
                project=project,
                repo=repo,
                workflow=workflow,
                head_sha=tree.head_sha,
                timeout_seconds=DEFAULT_MERGE_CI_TIMEOUT_SECONDS,
            )
            ci_run_source = qa_case_ci_covering_run.classify(
                existing,
                head_sha=tree.head_sha,
                required_inputs=workflow_inputs,
            )
            if ci_run_source == qa_case_ci_covering_run.DISPATCHED:
                ci_run_id = qa_case_ci_lane.dispatch_workflow(
                    project=project,
                    repo=repo,
                    workflow=workflow,
                    branch=branch,
                    request_id=qa_case_ci_covering_run.dispatch_request_id(
                        f"merge-gate:{ctx.item_id}:{tree.head_sha}",
                        tree.head_sha,
                        existing,
                    ),
                    timeout_seconds=DEFAULT_MERGE_CI_TIMEOUT_SECONDS,
                    inputs=workflow_inputs,
                )
            else:
                ci_run_id = existing.run_id
                _print(
                    f"[phase:tests] {ci_run_source} CI run {ci_run_id} already "
                    f"covering candidate {tree.head_sha[:12]}; not dispatching "
                    "a second suite"
                )
            if ci_run_source == qa_case_ci_covering_run.ADOPTED:
                known_conclusion = existing.conclusion
                exit_code = 0 if known_conclusion == "success" else 1
                poll_output = f"adopted completed run: {known_conclusion}"
            else:
                # A worker whose turn ends mid-poll would otherwise never
                # learn this verdict: the watcher streaming the poll below
                # dies with the turn, and nothing else was ever told a
                # session was owed it.
                merge_ci_verification_wait.record_wait_and_warn(
                    repo=repo,
                    run_id=ci_run_id,
                    head_sha=tree.head_sha,
                    public_ref=str(getattr(ctx, "public_ref", "") or ""),
                    warn=_print,
                )
                exit_code, poll_output = qa_case_ci_lane.await_workflow(
                    project=project,
                    repo=repo,
                    run_id=ci_run_id,
                    timeout_seconds=DEFAULT_MERGE_CI_TIMEOUT_SECONDS,
                )
            ci_head = _covered_head_sha(
                project=project,
                repo=repo,
                ci_run_id=ci_run_id,
                candidate_sha=tree.head_sha,
                worktree=cwd,
            )
        covered = verification_tree_binding.TreeIdentity(str(cwd), ci_head)
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        raw_result = json.dumps(
            {
                "repo": repo or None,
                "workflow": workflow,
                "branch": branch,
                "ci_workflow_inputs": workflow_inputs or None,
                "ci_run_id": ci_run_id or None,
                "ci_conclusion": "error",
                "ci_run_source": ci_run_source,
                "failure_class": "infrastructure_transient",
                "error": str(exc),
                "verification_tree": tree.as_payload(),
            },
            sort_keys=True,
        )
        try:
            run_id = _record_ci_run(
                ctx,
                scope=scope,
                command=command,
                workflow=workflow,
                verdict="error",
                raw_result=raw_result,
                duration_ms=duration_ms,
            )
        except Exception as record_exc:  # noqa: BLE001 - still block the merge
            _print(
                f"Error: CI unreachable or failed ({exc}); also could not "
                f"record evidence ({record_exc})",
                err=True,
            )
            return (1, "ci unreachable")
        _print(
            f"Error: CI verification unreachable or failed; recorded QA run "
            f"#{run_id}: {exc}",
            err=True,
        )
        return (1, "ci unreachable")

    duration_ms = int((time.monotonic() - started) * 1000)
    conclusion = known_conclusion or conclusion_from_poll(exit_code, poll_output)
    if not known_conclusion:
        merge_ci_verification_wait.resolve_if_received(
            run_id=ci_run_id,
            conclusion=conclusion,
        )
    run_url = f"https://github.com/{repo}/actions/runs/{ci_run_id}"
    verdict, failure_class = (
        ("pass", "") if conclusion == "success" else failure_verdict(conclusion)
    )
    raw_result = json.dumps(
        {
            "repo": repo,
            "workflow": workflow,
            "branch": branch,
            "ci_workflow_inputs": workflow_inputs or None,
            "ci_run_id": ci_run_id,
            "run_url": run_url,
            "exit_code": exit_code,
            "ci_conclusion": conclusion,
            "ci_run_source": ci_run_source,
            "failure_class": failure_class or None,
            "verification_tree": covered.as_payload(),
        },
        sort_keys=True,
    )
    try:
        run_id = _record_ci_run(
            ctx,
            scope=scope,
            command=command,
            workflow=workflow,
            verdict=verdict,
            raw_result=raw_result,
            duration_ms=duration_ms,
        )
    except Exception as exc:  # noqa: BLE001 - evidence failure blocks merge
        _print(f"Error: {exc}", err=True)
        return (1, "ci evidence recording failed")

    _print(f"[phase:tests] CI run {run_url} (qa_run #{run_id}, head {ci_head[:12]})")
    if verdict != "pass":
        no_verdict = verdict == "error"
        _print(
            f"CI reached no verdict on this candidate (CI conclusion={conclusion}, "
            f"{failure_class}); re-dispatch: re-run `yoke merge item`, which "
            "dispatches a fresh run on the same candidate."
            if no_verdict
            else f"Tests failed after integration (CI conclusion={conclusion}).",
            err=True,
        )
        if poll_output:
            _print(poll_output, err=True)
        return (1, "ci no verdict" if no_verdict else "tests failed")
    return None


__all__ = [
    "DEFAULT_MERGE_CI_TIMEOUT_SECONDS",
    "_should_route_ci",
    "run_ci_verification",
]
