"""Complete, read-only preflight for project bundle application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from yoke_cli.project_install import clone_excludes, git_boundary
from yoke_cli.project_install import cursor_permissions as cursor_permissions_layer
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import (
    settings_permissions as settings_permissions_layer,
    settings_status_line as settings_status_line_layer,
)
from yoke_cli.project_install import strategy as strategy_layer
from yoke_contracts.cursor_permissions import CURSOR_CONFIG_RELS


def preflight_apply(
    repo_root: Path,
    bundle: dict[str, Any],
    old_manifest: dict[str, Any],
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

    contracts = bundle.get("project_contract_files") or []
    strategies = bundle.get("strategy_files") or []
    files_layer.assert_safe_contract_paths(entry["path"] for entry in contracts)
    strategy_layer.assert_safe_strategy_paths(entry["path"] for entry in strategies)
    write_targets = [
        *(entry["path"] for entry in contracts),
        *strategy_layer.strategy_mutation_paths(strategies),
        *(rel for rel in CURSOR_CONFIG_RELS if rel not in skip),
    ]
    files_layer.assert_file_targets_plannable(
        repo_root,
        write_targets,
        context="project install apply",
    )
    prior_targets = [
        *dict(old_manifest.get("contract_files", {})),
        *dict(old_manifest.get("strategy_files", {})),
    ]
    files_layer.assert_resolved_targets_within(
        repo_root,
        prior_targets,
        context="prior manifest mutation",
    )

    result = {
        "settings_permissions_preview": (
            settings_permissions_layer.preview_settings_permissions(
                repo_root,
                bundle.get("claude_settings_permissions"),
                old_manifest.get("settings_permissions"),
            )
        ),
        "settings_status_line_preview": (
            settings_status_line_layer.preview_settings_status_line(
                repo_root,
                bundle.get(settings_status_line_layer.MANAGED_STATUS_LINE_KEY),
            )
        ),
        "cursor_permissions_preview": cursor_permissions_layer.preview_cursor_permissions(
            repo_root, skip=skip
        ),
        "clone_excludes_would_add": clone_excludes.preview(repo_root),
        "settings_skip": skip,
    }

    from yoke_cli.project_install.recovery_checkout import plan

    result["checkout"] = plan(repo_root, bundle, old_manifest, result)
    return result


__all__ = ["preflight_apply"]
