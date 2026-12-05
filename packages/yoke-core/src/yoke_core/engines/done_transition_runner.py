"""Done-transition state machine."""

from __future__ import annotations

import os
import sys
import tempfile

from yoke_core.domain.workflow_behavior import (
    generates_task_graph,
    release_note_category,
    requires_plan_simulation,
)
from yoke_core.engines.done_transition_finalize import finish_done_transition
from yoke_core.engines.done_transition_preconditions import (
    enforce_preconditions as _enforce_preconditions,
    load_done_context_with_current_lane,
)
from yoke_core.engines.done_transition_branch_lookup import (
    branch_exists_for_item,
)
from yoke_core.engines.done_transition_runtime import _reseat_runtime_paths
from yoke_core.engines.done_transition_satisfiers import check_done_satisfiers
from yoke_contracts.public_ref import ITEM_NOT_FOUND

def _parent():
    from yoke_core.engines import done_transition as _dt

    return _dt

def run(
    item_id: int,
    *,
    env_name: str = "",
    skip_simulation: bool = False,
    skip_deploy: bool = False,
    skip_qa: bool = False,
) -> int:
    """Execute the done-transition state machine; return its exit code."""
    mw = _parent()
    _resolve_project_context = mw._resolve_project_context
    _query_item_field = mw._query_item_field
    _check_simulation_gate = mw._check_simulation_gate
    _check_merge_guard = mw._check_merge_guard
    _handle_resume_from_step6 = mw._handle_resume_from_step6
    _handle_already_done = mw._handle_already_done
    _check_deployment_redirect = mw._check_deployment_redirect
    _run_git = mw._run_git
    _cleanup_stale_branches = mw._cleanup_stale_branches
    _check_deployment_flow_guard = mw._check_deployment_flow_guard
    _update_status_to_done = mw._update_status_to_done
    _cascade_epic_tasks_to_done = mw._cascade_epic_tasks_to_done
    _finalize_done_local_side_effects = mw._finalize_done_local_side_effects

    from yoke_core.domain.public_item_target import public_item_target

    item_ref = public_item_target(item_id).public_ref
    result = mw.TransitionResult(item=item_ref)
    result_file = os.path.join(
        os.environ.get("TMPDIR", tempfile.gettempdir()),
        f"done-transition-result.{item_ref}.json",
    )

    repo_root = mw._resolve_repo_root()
    if not repo_root:
        return result.fail(result_file, 2, "1")
    os.chdir(repo_root)
    sys.path[0] = str(repo_root)
    _reseat_runtime_paths(repo_root)
    result.add_step("1")
    print(f"YOKE_REPO_ROOT={repo_root}")
    context = load_done_context_with_current_lane(item_ref)
    if isinstance(context, str):
        print(f"Error: {context}", file=sys.stderr)
        return result.fail(result_file, 2, "2")
    if context is None:
        print(f"Error: {ITEM_NOT_FOUND}.", file=sys.stderr)
        return result.fail(result_file, 2, "2")

    public_ref = context.public_ref
    result.item = public_ref
    title = context.title
    old_status = context.stage_id
    lane_branch = context.lane_branch
    workflow = context.workflow
    has_task_graph = generates_task_graph(workflow)
    task_parent_ref = public_ref if has_task_graph else ""
    item_project = context.project
    result.old_status = result.new_status = old_status
    if lane_branch in ("null", ""):
        lane_branch = ""
    print(f"\n=== Done transition: {public_ref} ===")
    print(f"Title: {title}")
    print(f"Old status: {old_status}")
    print(f"Workflow: {workflow.workflow_id}@{workflow.version}\n")
    result.add_step("2")

    project_repo, project_default_branch = _resolve_project_context(
        item_id, item_project, repo_root
    )
    if item_project:
        print(f"Project: {item_project} (repo: {project_repo})")

    deploy_flow = _query_item_field(public_ref, "deployment_flow")
    if deploy_flow in ("null", ""):
        deploy_flow = ""

    base_branch = mw._get_base_branch(project_default_branch, project_repo)

    if requires_plan_simulation(workflow):
        sim_exit = _check_simulation_gate(
            item_id, skip_simulation, public_ref=public_ref
        )
        if sim_exit is not None:
            return result.fail(result_file, sim_exit, "2a")
    result.add_step("2a")
    if (
        blocked_exit := mw._check_blocked_flag(item_id, public_ref=public_ref)
    ) is not None:
        return result.fail(result_file, blocked_exit, "2a-blocked")

    branch_already_merged = _check_merge_guard(lane_branch, project_repo, base_branch)
    result.add_step("2b")

    if not branch_already_merged:
        empty_exit = mw._check_empty_branch(
            lane_branch,
            project_repo,
            base_branch,
            item_id,
            public_ref=public_ref,
        )
        if empty_exit is not None:
            print(f"RESULT_FILE={result_file}")
            return result.fail(result_file, empty_exit, "2c-empty-branch")
    result.add_step("2c")

    already_done, resume_from_step6 = mw._check_recovery(
        old_status, lane_branch, workflow
    )

    if already_done:
        return _handle_already_done(
            item_id, project_repo, result, result_file, public_ref=public_ref
        )

    if (
        resume_from_step6
        and (
            rc := _handle_resume_from_step6(
                item_id,
                project_repo,
                base_branch,
                old_status,
                result,
                result_file,
                public_ref=public_ref,
            )
        )
        is not None
    ):
        return rc

    retry = f'`yoke merge item {public_ref} --result "<result>" --verification "<evidence>"`'
    if not resume_from_step6 and (refusal := mw._pre_merge_commit(repo_root, retry=retry)):
        print(f"\n{refusal}", file=sys.stderr)
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, 4, "3")
    result.add_step("3")

    if not resume_from_step6:
        redirect = _check_deployment_redirect(
            deploy_flow, skip_deploy, item_id, public_ref=public_ref
        )
        if redirect is not None:
            print(f"RESULT_FILE={result_file}")
            return result.fail(result_file, redirect, "3b")
    result.add_step("3b")

    merge_ran = False
    merge_output = ""
    # A recorded lane branch IS an implementation branch; the no-lane
    # path below probes for an orphaned one.
    lane_branch_exists = bool(lane_branch)
    if not resume_from_step6:
        if lane_branch and not branch_already_merged:
            merge_exit, merge_output, _ = mw._do_merge(
                item_id,
                lane_branch,
                base_branch,
                task_parent_ref,
                project_repo,
                item_project,
                public_ref=public_ref,
            )
            if merge_exit == 0:
                merge_ran = True
            # 9 is also Done's blocked-flag refusal; no consumer tells them apart.
            elif merge_exit in (1, 3, 4, 9):
                if merge_exit == 9:
                    print("\nLanding pending: the branch has not landed yet.", file=sys.stderr)
                elif merge_exit == 1:
                    print(
                        f"\nError: Merge of branch '{lane_branch}' failed.",
                        file=sys.stderr,
                    )
                elif merge_exit == 3:
                    print("\nMerge halted: agent resolution required.", file=sys.stderr)
                elif merge_exit == 4:
                    print("\nHARD STOP: User-authored files at risk.", file=sys.stderr)
                if merge_output:
                    print(merge_output, file=sys.stderr)
                print(f"RESULT_FILE={result_file}")
                return result.fail(result_file, merge_exit)
            else:
                print(
                    f"\nError: Merge exited with unexpected code {merge_exit}.",
                    file=sys.stderr,
                )
                if merge_output:
                    print(merge_output, file=sys.stderr)
                print(f"RESULT_FILE={result_file}")
                return result.fail(result_file, merge_exit)
        elif branch_already_merged:
            print("Branch already merged — skipping merge step.")
        else:
            lane_branch_exists = branch_exists_for_item(
                item_id,
                project_repo=project_repo,
                run_git=_run_git,
                connect=mw._connect,
            )

    result.add_step("4")
    if merge_ran:
        result.merge_ran = True

    print("\n=== Step 4s: Merge and delivery satisfiers ===")
    satisfier_block = check_done_satisfiers(
        public_ref,
        merge_ran=merge_ran,
        branch_already_merged=bool(branch_already_merged or resume_from_step6),
        branch_exists=lane_branch_exists,
        target_status=workflow.completion_stage_id,
    )
    if satisfier_block:
        print(f"\nBlocked: {satisfier_block}", file=sys.stderr)
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, 7, "4s")
    result.add_step("4s")

    from yoke_core.engines.done_transition_cleanup import _has_foreign_claim

    cleanup_foreign_claim = _has_foreign_claim(public_ref)
    cwd = mw._verify_cwd_after_merge(merge_ran, merge_output, project_repo, base_branch)
    if cwd is None:
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, 2)
    result.add_step("5")

    mw._schema_gate(merge_ran=merge_ran, project_repo=project_repo)
    result.add_step("5a")

    from yoke_core.domain.workflow_behavior import delivery_redirect_stage

    deploy_guard = _check_deployment_flow_guard(
        item_id,
        deploy_flow,
        skip_deploy,
        old_status,
        delivery_redirect_stage(workflow),
        public_ref=public_ref,
        workflow_id=workflow.workflow_id,
    )
    if deploy_guard is not None:
        exit_code, new_status = deploy_guard
        result.new_status = new_status
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, exit_code, "5b")
    result.add_step("5b")

    if _enforce_preconditions(
        public_ref,
        deploy_flow,
        requires_plan_simulation(workflow),
    ):
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, 7, "5c-preconditions")
    result.add_step("5c")
    print("\n=== Step 6: Update status to done ===")
    mw._populate_merged_at(public_ref)

    success = _update_status_to_done(
        item_id,
        skip_qa,
        public_ref=public_ref,
        target_status=workflow.completion_stage_id,
    )
    if not success:
        verify = _query_item_field(public_ref, "status")
        print(
            f"Error: Status update failed after retries — item is still '{verify}'.",
            file=sys.stderr,
        )
        print(f"Re-run {retry} to resume from step 6.", file=sys.stderr)
        print(f"RESULT_FILE={result_file}")
        return result.fail(result_file, 1)
    result.new_status = workflow.completion_stage_id
    result.add_step("6")
    lane_authority_block = (
        "another or unknown claim was active" if cleanup_foreign_claim else ""
    )
    result.add_step("6a")  # reserved result slot

    _finalize_done_local_side_effects(
        public_ref,
        release_note_category(workflow),
        title,
        item_project,
        env_name,
        result=result,
    )

    if has_task_graph and task_parent_ref:
        _cascade_epic_tasks_to_done(
            item_id, public_ref=public_ref, target_status=workflow.completion_stage_id
        )
    for _s in ("6b", "6d", "7"):
        result.add_step(_s)
    return finish_done_transition(
        mw,
        result,
        result_file=result_file,
        item_id=item_id,
        title=title,
        old_status=old_status,
        workflow=workflow,
        repo_root=repo_root,
        merge_ran=merge_ran,
        public_ref=public_ref,
        prune_lane=lambda: _cleanup_stale_branches(
            item_id,
            lane_branch,
            project_repo,
            base_branch,
            authority_block=lane_authority_block,
        ),
    )
