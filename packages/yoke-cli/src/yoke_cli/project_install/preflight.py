"""Complete, read-only preflight for project bundle application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from yoke_cli.project_install import clone_excludes, git_boundary
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_cli.project_install import cursor_permissions as cursor_permissions_layer
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import hooks as hooks_layer
from yoke_cli.project_install import managed_markdown as managed_markdown_layer
from yoke_cli.project_install import (
    settings_permissions as settings_permissions_layer,
    settings_status_line as settings_status_line_layer,
)
from yoke_cli.project_install import strategy as strategy_layer
from yoke_cli.project_install import (
    instruction_discovery,
    skill_discovery,
    install_recovery,
)
from yoke_contracts.cursor_permissions import CURSOR_CONFIG_RELS


def preflight_apply(
    repo_root: Path,
    bundle: dict[str, Any],
    old_manifest: dict[str, Any],
    preserved_files: dict[str, str],
    *,
    tracked: git_boundary.TrackedPaths | None = None,
) -> dict[str, Any]:
    """Validate every predictable apply failure without touching the repo.

    The caller passes the bundle and manifest already narrowed to the paths
    Git does not track; ``tracked`` names the rest.
    """
    tracked = tracked or git_boundary.TrackedPaths()
    skip = git_boundary.tracked_settings(tracked)
    if old_manifest:
        files_layer.validate_manifest(old_manifest, source="prior install manifest")
    skill_discovery.validate_links(bundle.get("skill_discovery_links"))
    skill_discovery.preflight(repo_root, old_manifest.get("skill_discovery_links"))
    files_layer.validate_manifest(
        {"manifest_schema": files_layer.MANIFEST_SCHEMA, "files": preserved_files},
        source="preserved manifest files",
    )

    bundle_files = bundle["files"]
    contracts = bundle.get("project_contract_files") or []
    strategies = bundle.get("strategy_files") or []
    files_layer.assert_safe_bundle_paths(entry["path"] for entry in bundle_files)
    files_layer.assert_safe_contract_paths(entry["path"] for entry in contracts)
    strategy_layer.assert_safe_strategy_paths(entry["path"] for entry in strategies)

    managed_markdown = bundle.get("managed_markdown")
    managed_markdown_targets = (
        [
            entry["path"]
            for entry in managed_markdown_layer.resolve_targets(managed_markdown)
        ]
        if managed_markdown
        else []
    )
    write_targets = [
        *(entry["path"] for entry in bundle_files),
        *(entry["path"] for entry in contracts),
        *strategy_layer.strategy_mutation_paths(strategies),
        *(rel for rel in hooks_layer.SETTINGS_FILE_BY_HOOKS_KEY.values() if rel not in skip),
        *(rel for rel in CURSOR_CONFIG_RELS if rel not in skip),
        *managed_markdown_targets,
        files_layer.MANIFEST_REL,
    ]
    files_layer.assert_file_targets_plannable(
        repo_root,
        write_targets,
        context="project install apply",
    )
    prior_targets = [
        *dict(old_manifest.get("files", {})),
        *dict(old_manifest.get("contract_files", {})),
        *dict(old_manifest.get("strategy_files", {})),
    ]
    files_layer.assert_resolved_targets_within(
        repo_root,
        prior_targets,
        context="prior manifest mutation",
    )

    recovery = install_recovery.plan(repo_root, bundle, old_manifest)

    created_settings = set(old_manifest.get("created_settings_files", []))
    prior_hooks = {
        rel: list(records)
        for rel, records in dict(old_manifest.get("hook_entries", {})).items()
    }
    hook_plans = hooks_layer.preflight_hooks_settings(
        repo_root,
        bundle["hooks"],
        prior_hooks,
        created_settings,
        skip,
    )
    harness_health = instruction_discovery.preflight(repo_root)
    managed_markdown_preview = managed_markdown_layer.preview_managed_markdown(
        repo_root,
        managed_markdown,
    )
    settings_permissions_preview = (
        settings_permissions_layer.preview_settings_permissions(
            repo_root,
            bundle.get("claude_settings_permissions"),
            old_manifest.get("settings_permissions"),
        )
    )
    cursor_permissions_preview = cursor_permissions_layer.preview_cursor_permissions(
        repo_root, skip=skip
    )
    result = {
        "harness_health": harness_health,
        "install_recovery": recovery,
        "hook_plans": hook_plans,
        "managed_markdown_preview": managed_markdown_preview,
        "settings_permissions_preview": settings_permissions_preview,
        "settings_status_line_preview": (
            settings_status_line_layer.preview_settings_status_line(
                repo_root,
                bundle.get(settings_status_line_layer.MANAGED_STATUS_LINE_KEY),
            )
        ),
        "cursor_permissions_preview": cursor_permissions_preview,
        "clone_excludes_would_add": clone_excludes.preview(repo_root),
        "settings_skip": skip,
        "config_tracked": tracked.covers(PROJECT_CONFIG_REL),
    }

    from yoke_cli.project_install.recovery_checkout import plan

    recovery["removed_paths"] = sorted(
        set(recovery["prior_files"]) - set(recovery["candidate"]) - set(preserved_files)
    )
    recovery["checkout"] = plan(repo_root, bundle, old_manifest, result)
    return result


__all__ = ["preflight_apply"]
