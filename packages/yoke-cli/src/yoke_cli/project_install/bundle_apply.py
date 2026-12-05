"""Network-free application of a resolved project install bundle.

The install seeds project settings and strategy views and records what it
owns. Agents, the skill, docs and harness manifests ship in the yoke-core
package; hooks install once per machine. Bundle keys older servers sent for
those (``files``, ``hooks``, ``managed_markdown``, ``skill_discovery_links``)
are ignored.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from yoke_cli.project_install import clone_excludes, git_boundary
from yoke_cli.project_install import cursor_permissions as cursor_permissions_layer
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import install_recovery, retired_git_hooks
from yoke_cli.project_install import (
    settings_permissions as settings_permissions_layer,
)
from yoke_cli.project_install import (
    settings_status_line as settings_status_line_layer,
)
from yoke_cli.project_install import strategy as strategy_layer
from yoke_cli.project_install.files import (
    DISCARDED_PRIOR_CONTRACT_RECORDS_KEY,
    DISCARDED_PRIOR_STRATEGY_RECORDS_KEY,
    MODE_COPY,
    MODE_KEY,
)
from yoke_cli.project_install.preflight import preflight_apply
from yoke_contracts.cursor_permissions import CURSOR_PERMISSIONS_MANIFEST_KEY
from yoke_cli.project_install.contract_files import follow_installer_edit
from yoke_cli.project_install.installed_output_paths import YOKE_GITIGNORE_REL
from yoke_cli.project_install.validate import _validate_bundle

_MANIFEST_OWNED_KEYS = frozenset(
    {
        "manifest_schema",
        "yoke_version",
        "project_id",
        "project_slug",
        MODE_KEY,
        "contract_files",
        "strategy_files",
        strategy_layer.CREATED_KEY,
        clone_excludes.KEY,
        "settings_permissions",
        settings_status_line_layer.STATUS_LINE_MANIFEST_KEY,
        CURSOR_PERMISSIONS_MANIFEST_KEY,
        DISCARDED_PRIOR_CONTRACT_RECORDS_KEY,
        DISCARDED_PRIOR_STRATEGY_RECORDS_KEY,
    }
)


def apply_bundle(
    repo_root: Path,
    bundle: Dict[str, Any],
    *,
    source: str = "in-process",
    prior_manifest: Dict[str, Any] | None = None,
    retain_pending: bool = False,
) -> Dict[str, Any]:
    """Apply a resolved bundle to ``repo_root`` (the network-free core)."""
    _validate_bundle(bundle)
    tracked, bundle, old_manifest, tracked_preserved = git_boundary.writable_inputs(
        repo_root, bundle, prior_manifest
    )
    contract_files: List[Dict[str, str]] = bundle.get("project_contract_files") or []
    strategy_files: List[Dict[str, str]] = bundle.get("strategy_files") or []
    preflight = preflight_apply(repo_root, bundle, old_manifest, tracked=tracked)
    skip = preflight["settings_skip"]

    warnings: list[str] = []
    git_hooks_removed = retired_git_hooks.remove(
        repo_root, manifest=old_manifest, warnings=warnings
    )
    excludes = install_recovery.begin(repo_root, preflight["checkout"], old_manifest)
    contract_map, contract_written, contract_existing, contract_adopted = (
        files_layer.apply_contract_files(
            repo_root,
            contract_files,
            dict(old_manifest.get("contract_files") or {}),
        )
    )
    # Seed-if-missing never backfills an existing .yoke/.gitignore, so a
    # project onboarded before an ignore name (e.g. `strategy/`) entered the
    # canonical set would keep tracking those views. Reconcile the existing
    # file up to the canonical ignore set on every install.
    gitignore_backfilled = follow_installer_edit(
        repo_root,
        contract_map,
        YOKE_GITIGNORE_REL,
        lambda: files_layer.reconcile_gitignore(repo_root, contract_files),
    )
    strategy_absent = strategy_layer.absent_views(repo_root, strategy_files)
    (
        strategy_map,
        strategy_written,
        strategy_unchanged,
        strategy_preserved,
        strategy_warnings,
    ) = strategy_layer.apply_strategy_files(
        repo_root,
        strategy_files,
        dict(old_manifest.get("strategy_files") or {}),
    )
    warnings.extend(strategy_warnings)
    strategy_created = strategy_layer.created_views(
        strategy_absent, strategy_written, old_manifest.get(strategy_layer.CREATED_KEY) or [], strategy_map
    )

    # The Claude permissions and status-line seed in the excluded
    # .claude/settings.local.json own only their own region.
    settings_permissions_record, settings_permissions_report = (
        settings_permissions_layer.apply_settings_permissions(
            repo_root,
            bundle.get("claude_settings_permissions"),
            old_manifest.get("settings_permissions"),
        )
    )
    # Claude's status line: the only surface stating the served context
    # window, so a project without one can attest no Claude session's.
    settings_status_line_record, settings_status_line_report = (
        settings_status_line_layer.apply_settings_status_line(
            repo_root,
            bundle.get(settings_status_line_layer.MANAGED_STATUS_LINE_KEY),
            old_manifest.get(settings_status_line_layer.STATUS_LINE_MANIFEST_KEY),
        )
    )
    # Cursor's command-approval and network-sandbox regions. Their content is
    # resolved from this machine's config rather than the bundle, because the
    # allowed origins name the control plane this machine talks to.
    cursor_permissions_records, cursor_permissions_report = (
        cursor_permissions_layer.apply_cursor_permissions(
            repo_root,
            prior_records=old_manifest.get(CURSOR_PERMISSIONS_MANIFEST_KEY),
            skip=skip,
        )
    )

    # Carry other keys forward: the checkout registration and fields a newer
    # CLI wrote must survive this whole-object rewrite.
    manifest = {
        key: value
        for key, value in old_manifest.items()
        if key not in _MANIFEST_OWNED_KEYS
    }
    manifest.update({
        "manifest_schema": files_layer.MANIFEST_SCHEMA,
        "yoke_version": bundle["yoke_version"],
        "project_id": bundle["project_id"],
        "project_slug": bundle["project_slug"],
        MODE_KEY: MODE_COPY,
        "contract_files": contract_map,
        "strategy_files": strategy_map,
        strategy_layer.CREATED_KEY: strategy_created,
        clone_excludes.KEY: excludes["owned"],
        "settings_permissions": settings_permissions_record,
        settings_status_line_layer.STATUS_LINE_MANIFEST_KEY: (
            settings_status_line_record
        ),
        CURSOR_PERMISSIONS_MANIFEST_KEY: cursor_permissions_records,
    })
    excludes.update(
        git_boundary.converge_excludes(repo_root, manifest, tracked, excludes["owned"])
    )
    manifest[clone_excludes.KEY] = excludes["owned"]
    manifest_file = files_layer.write_manifest(repo_root, manifest)
    if not retain_pending:
        install_recovery.finish(repo_root)
    return {
        "operation": "install",
        MODE_KEY: MODE_COPY,
        "repo_root": str(repo_root),
        "project_id": bundle["project_id"],
        "project_slug": bundle["project_slug"],
        "yoke_version": bundle["yoke_version"],
        "source": source,
        git_boundary.REPORT_KEY: tracked_preserved,
        "contract_files_written": contract_written,
        "contract_files_existing": contract_existing,
        "contract_files_adopted": contract_adopted,
        "prior_contract_records_discarded": list(
            old_manifest.get(DISCARDED_PRIOR_CONTRACT_RECORDS_KEY) or []
        ),
        "prior_strategy_records_discarded": list(
            old_manifest.get(DISCARDED_PRIOR_STRATEGY_RECORDS_KEY) or []
        ),
        "gitignore_ignores_backfilled": gitignore_backfilled,
        "strategy_files_written": strategy_written,
        "strategy_files_unchanged": strategy_unchanged,
        "strategy_files_preserved_edited": strategy_preserved,
        "project_policy_capabilities": (
            bundle.get("project_policy_capabilities") or {}
        ),
        "git_hooks_removed": git_hooks_removed,
        clone_excludes.KEY: excludes,
        "settings_permissions_actions": settings_permissions_report["actions"],
        "settings_status_line_actions": settings_status_line_report["actions"],
        "cursor_permissions_actions": cursor_permissions_report["actions"],
        "manifest": str(manifest_file),
        "machine_config_newly_registered": False,
        "warnings": warnings,
    }


__all__ = ["apply_bundle"]
