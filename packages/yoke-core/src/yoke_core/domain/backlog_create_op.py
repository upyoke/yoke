"""Backlog create operation — `execute_create` validates a new item via
the mutation layer, allocates a numeric ID, INSERTs the row, optionally
records session attribution, and triggers the GitHub sync. Honors
`dry_run` for preview-only flows.
"""

from __future__ import annotations

import sys
import time
from typing import Any, Mapping, Optional, TextIO

from . import db_backend
from yoke_core.domain.db_helpers import connect
from yoke_core.domain.backlog_queries import (
    _assert_write_db_ready,
    _get_next_id,
    _now_iso,
    _resolve_write_db_path,
)
from yoke_core.domain.project_identity import (
    allocate_project_sequence,
    render_item_ref,
    resolve_project,
)
from yoke_core.domain.backlog_github_mirror_state import sync_and_record_mirror
from yoke_core.domain.backlog_item_db_writes import _insert_item
from yoke_core.domain.backlog_session_attribution import (
    record_touched_item,
)
from yoke_core.domain.item_entry_surface import enforce_item_entry_allowed
from yoke_core.domain.item_identity_conflict import (
    identity_conflict_refusal,
    is_item_identity_conflict,
)
from yoke_core.domain.item_spec_completeness import SPEC_REQUIRED_CODE
from yoke_core.domain.item_source_actor import (
    ItemSourceActorResolutionError,
    coerce_explicit_item_source,
    resolve_item_source_actor,
)
from yoke_core.domain.task_workflow_project_guard import task_in_code_project_refusal


def execute_create(
    title: str,
    workflow: Optional[str] = None,
    priority: Optional[str] = None,
    project: Optional[str] = None,
    deployment_flow: Optional[str] = None,
    status: Optional[str] = None,
    source: Optional[str] = None,
    owner: Optional[str] = None,
    session_id: Optional[str] = None,
    dry_run: bool = False,
    entry_surface: Optional[str] = None,
    spec: Optional[str] = None,
    workflow_posture: Optional[Mapping[str, Any]] = None,
    strategy_doc: Optional[str] = None,
    out: TextIO = sys.stdout,
) -> dict:
    """Validate and file into the caller's explicitly selected project.

    ``strategy_doc`` links the item to its steering scope in the creation
    transaction. Persistent creates require a permitted typed entry surface.
    Every create, preview included, requires a spec beyond the title.
    """
    from yoke_core.domain import mutations

    if not workflow or not workflow.strip():
        return {"success": False, "error": "workflow is required"}

    # Validate via mutation layer
    db_path = _resolve_write_db_path()
    _assert_write_db_ready(db_path)

    conn = connect(db_path)
    try:
        try:
            if source is None:
                source_actor_id = resolve_item_source_actor(conn, session_id)
            else:
                source_actor_id = coerce_explicit_item_source(conn, source)
            if owner is None:
                owner_actor_id = source_actor_id
            else:
                owner_actor_id = coerce_explicit_item_source(conn, owner)
        except ItemSourceActorResolutionError as exc:
            return {"success": False, "error": str(exc)}

        if not str(project or "").strip():
            from yoke_core.domain.project_selection import missing_project_on_connection

            return {
                "success": False,
                "error": missing_project_on_connection(
                    conn,
                    actor_id=source_actor_id,
                ),
                "error_code": "project_required",
            }

        source_token = str(source_actor_id)
        owner_token = str(owner_actor_id)

        from yoke_core.domain.deployment_flow_validator import (
            normalize_deployment_flow_value,
            validate_and_lookup_flow_project,
        )

        deployment_flow = normalize_deployment_flow_value(deployment_flow)
        project_identity = resolve_project(conn, project)
        assert project_identity is not None
        flow_project, flow_err = validate_and_lookup_flow_project(
            conn, deployment_flow, project
        )
        if flow_err:
            return {"success": False, "error": flow_err}

        if priority is None:
            from yoke_core.domain.project_settings import get_project_str_for_id

            priority = get_project_str_for_id(
                project_identity.id,
                "default_priority",
            )

        from yoke_core.domain.workflow_registry import (
            resolve_current_workflow_pin,
        )

        from yoke_core.domain.workflow_runtime import load_workflow_runtime

        workflow_id, workflow_version_id = resolve_current_workflow_pin(
            conn,
            workflow,
        )
        workflow_runtime = load_workflow_runtime(
            conn,
            workflow_id=workflow_id,
            workflow_version_id=workflow_version_id,
        )
        intake_block = enforce_item_entry_allowed(
            workflow=workflow_runtime,
            entry_surface=entry_surface,
            dry_run=dry_run,
            db_path=db_path,
        )
        if intake_block:
            return {"success": False, "error": intake_block}
        clean_spec = None if spec is None else str(spec)
        from yoke_core.domain.item_posture_validation import (
            ItemPostureError,
            validate_item_posture,
        )

        try:
            normalized_posture = validate_item_posture(
                conn,
                definition=workflow_runtime.definition,
                project_id=project_identity.id,
                posture=workflow_posture,
            )
        except (ItemPostureError, LookupError) as exc:
            return {"success": False, "error": str(exc)}

        if strategy_doc:
            from yoke_core.domain.strategy_docs import (
                StrategyDocMissingError,
                get_doc,
            )

            try:
                get_doc(conn, project_identity.id, strategy_doc)
            except StrategyDocMissingError as exc:
                return {
                    "success": False,
                    "error": (
                        f"{exc}; list this project's documents with "
                        f"`yoke strategy doc list --project {project}` or "
                        "file without --strategy-doc and link the item later "
                        "with `yoke strategy execution link`"
                    ),
                }

        from yoke_core.domain.project_title_policy import resolve_title_max_length

        result = mutations.prepare_create(
            title=title,
            workflow=workflow_runtime,
            priority=priority,
            project=project_identity.slug,
            deployment_flow=deployment_flow,
            flow_project=flow_project,
            status=status,
            title_max_length=resolve_title_max_length(conn, project_identity.id),
            spec=clean_spec,
        )

        if not result.success:
            refusal = {
                "success": False,
                "error": result.error or "Unknown validation error",
            }
            if result.error_code == "SPEC_REQUIRED":
                refusal["error_code"] = SPEC_REQUIRED_CODE
            return refusal

        task_refusal = task_in_code_project_refusal(
            conn,
            workflow_id=workflow_id,
            project_id=project_identity.id,
            project_slug=project_identity.slug,
        )
        if task_refusal:
            return task_refusal

        if dry_run:
            next_id = _get_next_id(conn)
            next_sequence = allocate_project_sequence(conn, project_identity.id)
            print(
                f"[DRY-RUN] Would create: {project_identity.public_item_prefix}-{next_sequence}",
                file=out,
            )
            print(f"[DRY-RUN]   Title: {title}", file=out)
            print(
                f"[DRY-RUN]   Workflow: {workflow_id} (version row {workflow_version_id})",
                file=out,
            )
            print(
                f"[DRY-RUN]   Status: {status or workflow_runtime.stage_ids[0]}",
                file=out,
            )
            print(f"[DRY-RUN]   Priority: {priority}", file=out)
            print(f"[DRY-RUN]   Project: {project}", file=out)
            if deployment_flow:
                print(f"[DRY-RUN]   Deployment Flow: {deployment_flow}", file=out)
            print(f"[DRY-RUN]   Source actor: {source_token}", file=out)
            print(f"[DRY-RUN]   Owner actor: {owner_token}", file=out)
            print(
                "[DRY-RUN] No files created, DB not modified, GitHub not synced.",
                file=out,
            )
            return {"success": True, "item_id": next_id, "dry_run": True}

        # A concurrent create may take the chosen id or sequence: choose again.
        now = _now_iso()
        body = f"# {title}\n"
        max_retries = 3

        for attempt in range(max_retries):
            current_id = _get_next_id(conn)
            current_sequence = allocate_project_sequence(conn, project_identity.id)
            try:
                _insert_item(
                    conn,
                    current_id,
                    title,
                    status or workflow_runtime.stage_ids[0],
                    priority,
                    0,
                    None,
                    None,
                    body,
                    now,
                    now,
                    source_token,
                    project_identity.id,
                    current_sequence,
                    deployment_flow,
                    owner=owner_token,
                    workflow_id=workflow_id,
                    workflow_version_id=workflow_version_id,
                    spec=clean_spec,
                    workflow_posture=normalized_posture,
                    commit=False,
                )
                from yoke_core.domain.item_posture_plan_attach import (
                    bind_filed_item_posture,
                )

                bind_filed_item_posture(
                    conn,
                    item_id=current_id,
                    definition=workflow_runtime.definition,
                    posture=normalized_posture,
                    actor_id=source_actor_id,
                )
                if strategy_doc:
                    from yoke_core.domain.strategy_execution_linking import (
                        link_execution_document,
                    )

                    link_execution_document(
                        conn,
                        item_id=current_id,
                        project_id=project_identity.id,
                        slug=strategy_doc,
                        actor_id=source_actor_id,
                        session_id=session_id,
                        commit=False,
                    )
                conn.commit()
                break
            except db_backend.integrity_error_types(conn) as exc:
                conn.rollback()
                if not is_item_identity_conflict(exc):
                    raise
                if attempt < max_retries - 1:
                    time.sleep(0.1)
                    continue
                return {"success": False, "error": identity_conflict_refusal(attempt)}
            except ItemPostureError as exc:
                conn.rollback()
                return {"success": False, "error": str(exc)}
            except Exception:
                conn.rollback()
                raise

        record_touched_item(conn, current_id, session_id)

        public_ref = render_item_ref(conn, current_id)
        print(f"Created: {public_ref}", file=out)

        # A create is authoritative on its own; the mirror is a second write
        # that can fail, so record what the mirror became instead of
        # reporting success over an issue that was never opened.
        github_mirror = sync_and_record_mirror(
            conn,
            item_id=current_id,
            public_ref=public_ref,
            project=project,
            out=out,
        )

    finally:
        conn.close()

    return {
        "success": True,
        "item_id": current_id,
        "public_ref": public_ref,
        "github_mirror": github_mirror,
    }


__all__ = [
    "execute_create",
]
