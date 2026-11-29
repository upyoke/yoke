"""Network-free application of a resolved project install bundle."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from yoke_cli.project_install import clone_excludes, git_boundary
from yoke_cli.project_install import cursor_permissions as cursor_permissions_layer
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import retired_git_hooks
from yoke_cli.project_install import hooks as hooks_layer
from yoke_cli.project_install import managed_markdown as managed_markdown_layer
from yoke_cli.project_install import (
    settings_permissions as settings_permissions_layer,
)
from yoke_cli.project_install import (
    settings_status_line as settings_status_line_layer,
)
from yoke_cli.project_install import strategy as strategy_layer
from yoke_cli.project_install import (
    skill_discovery,
    install_recovery,
)
from yoke_cli.project_install.files import (
    DISCARDED_PRIOR_CONTRACT_RECORDS_KEY,
    DISCARDED_PRIOR_STRATEGY_RECORDS_KEY,
    MODE_COPY,
    MODE_KEY,
)
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.preflight import preflight_apply
from yoke_contracts.cursor_permissions import CURSOR_PERMISSIONS_MANIFEST_KEY
from yoke_cli.project_install import hook_trust_report
from yoke_cli.project_install.contract_files import follow_installer_edit
from yoke_cli.project_install.file_line_managed_exceptions import (
    ensure_managed_file_line_exceptions,
    managed_markdown_paths,
)
from yoke_cli.project_install.installed_output_paths import YOKE_GITIGNORE_REL
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_cli.project_install.validate import _validate_bundle

_MANIFEST_OWNED_KEYS = frozenset(
    {
        "manifest_schema",
        "yoke_version",
        "project_id",
        "project_slug",
        MODE_KEY,
        "files",
        "contract_files",
        "strategy_files",
        "created_settings_files",
        strategy_layer.CREATED_KEY,
        "hook_entries",
        clone_excludes.KEY,
        "managed_markdown",
        "skill_discovery_links",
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
    operation: str = "install",
    source: str = "in-process",
    prior_manifest: Dict[str, Any] | None = None,
    preserved_manifest_files: Dict[str, str] | None = None,
    retain_pending: bool = False,
) -> Dict[str, Any]:
    """Apply a resolved bundle to ``repo_root`` (the network-free core)."""
    _validate_bundle(bundle)
    tracked, bundle, old_manifest, tracked_preserved = git_boundary.writable_inputs(
        repo_root, bundle, prior_manifest
    )
    skip = git_boundary.tracked_settings(tracked)
    bundle_files: List[Dict[str, str]] = bundle["files"]
    files_layer.assert_safe_bundle_paths(e["path"] for e in bundle_files)
    contract_files: List[Dict[str, str]] = bundle.get("project_contract_files") or []
    files_layer.assert_safe_contract_paths(e["path"] for e in contract_files)
    strategy_files: List[Dict[str, str]] = bundle.get("strategy_files") or []
    strategy_layer.assert_safe_strategy_paths(e["path"] for e in strategy_files)
    preserved_files = {
        rel: digest
        for rel, digest in dict(preserved_manifest_files or {}).items()
        if not tracked.covers(rel)
    }
    files_layer.assert_safe_bundle_paths(preserved_files)
    rendered_paths = {entry["path"] for entry in bundle_files}
    overlap = sorted(rendered_paths & set(preserved_files))
    if overlap:
        raise ProjectInstallError(
            "preserved manifest files overlap rendered bundle paths: "
            + ", ".join(overlap)
        )

    preflight = preflight_apply(
        repo_root,
        bundle,
        old_manifest,
        preserved_files,
        tracked=tracked,
    )

    hook_warnings: list[str] = []
    git_hooks_removed = retired_git_hooks.remove(
        repo_root, manifest=old_manifest, warnings=hook_warnings
    )
    excludes = install_recovery.begin(repo_root, preflight["install_recovery"], old_manifest)
    hashes, written = files_layer.apply_files(repo_root, bundle_files)
    hashes.update(preserved_files)
    pruned, skipped, warnings = files_layer.prune_files(
        repo_root,
        preflight["install_recovery"]["prior_files"],
        hashes,
    )
    warnings.extend(hook_warnings)
    discovery_written = skill_discovery.apply(
        repo_root, old_manifest.get("skill_discovery_links")
    )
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
    # file up to the canonical ignore set on every install/refresh.
    gitignore_backfilled = follow_installer_edit(
        repo_root,
        contract_map,
        YOKE_GITIGNORE_REL,
        lambda: files_layer.reconcile_gitignore(repo_root, contract_files),
    )
    # Keep generated rules exempt from the authored-file checks. A config
    # this run creates is the install's own, recorded like a seeded file.
    config_existed = (repo_root / PROJECT_CONFIG_REL).exists()
    file_line_exceptions = (
        {"attempted": False, "status": "tracked", "added": [], "migrated": []}
        if tracked.covers(PROJECT_CONFIG_REL)
        else follow_installer_edit(
            repo_root,
            contract_map,
            PROJECT_CONFIG_REL,
            lambda: ensure_managed_file_line_exceptions(
                repo_root, managed_markdown_paths(bundle)
            ),
        )
    )
    if not config_existed and (repo_root / PROJECT_CONFIG_REL).is_file():
        contract_map[PROJECT_CONFIG_REL] = files_layer.sha256_text(
            (repo_root / PROJECT_CONFIG_REL).read_text(encoding="utf-8")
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
    created_settings = set(old_manifest.get("created_settings_files") or [])
    prior_hook_entries: Dict[str, List[Dict[str, Any]]] = {
        rel: list(records or [])
        for rel, records in (old_manifest.get("hook_entries") or {}).items()
    }
    hook_entries: Dict[str, List[Dict[str, Any]]] = {}
    hooks_added: Dict[str, List[Dict[str, Any]]] = {}
    hooks_removed: Dict[str, List[Dict[str, Any]]] = {}
    hook_trust: List[str] = []
    for hooks_key, settings_rel in sorted(
        hooks_layer.SETTINGS_FILE_BY_HOOKS_KEY.items()
    ):
        if settings_rel in skip:
            continue
        subtree = bundle["hooks"][hooks_key]
        result = hooks_layer.reconcile_hooks_file(
            repo_root,
            settings_rel,
            subtree,
            prior_hook_entries.get(settings_rel, []),
            created_by_install=settings_rel in created_settings,
        )
        if result["created"]:
            created_settings.add(settings_rel)
        if result["deleted_file"]:
            created_settings.discard(settings_rel)
        if result["added"]:
            hooks_added[settings_rel] = result["added"]
        if result["removed"]:
            hooks_removed[settings_rel] = result["removed"]
        hook_entries[settings_rel] = hooks_layer.provided_records(subtree)
        # Codex re-requires approval whenever the glue it hashed changes,
        # so a fresh write and an entry-level update owe the operator the
        # same sentence — and a no-op reconcile owes none. Harnesses with
        # no gate contribute no sentence.
        teaching = hook_trust_report.teaching_for_hooks_key(hooks_key)
        if teaching and (result["added"] or result["removed"]):
            hook_trust.append(teaching)

    # Canonical AGENTS.md and the Claude permissions seed in the excluded
    # .claude/settings.local.json own only their own region and preserve
    # everything else in those files.
    managed_markdown_records, managed_markdown_report = (
        managed_markdown_layer.apply_managed_markdown(
            repo_root,
            bundle.get("managed_markdown"),
            old_manifest.get("managed_markdown"),
        )
    )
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

    # Carry unknown top-level manifest keys forward: a field written by a
    # newer CLI must survive this version's whole-object rewrite (the
    # contract_files key was demonstrably dropped this way by older CLIs).
    manifest = {
        key: value
        for key, value in old_manifest.items()
        if key not in _MANIFEST_OWNED_KEYS
    }
    manifest.update(
        {
            "manifest_schema": files_layer.MANIFEST_SCHEMA,
            "yoke_version": bundle["yoke_version"],
            "project_id": bundle["project_id"],
            "project_slug": bundle["project_slug"],
            MODE_KEY: MODE_COPY,
            "files": hashes,
            "contract_files": contract_map,
            "strategy_files": strategy_map,
            strategy_layer.CREATED_KEY: strategy_created,
            "created_settings_files": sorted(created_settings),
            "hook_entries": hook_entries,
            clone_excludes.KEY: excludes["owned"],
            "managed_markdown": managed_markdown_records,
            "skill_discovery_links": dict(bundle["skill_discovery_links"]),
            "settings_permissions": settings_permissions_record,
            settings_status_line_layer.STATUS_LINE_MANIFEST_KEY: (
                settings_status_line_record
            ),
            CURSOR_PERMISSIONS_MANIFEST_KEY: cursor_permissions_records,
        }
    )
    excludes.update(
        git_boundary.converge_excludes(repo_root, manifest, tracked, excludes["owned"])
    )
    manifest[clone_excludes.KEY] = excludes["owned"]
    manifest_file = files_layer.write_manifest(repo_root, manifest)
    install_recovery.finish(repo_root, hashes, clear_pending=not retain_pending)
    return {
        "operation": operation,
        MODE_KEY: MODE_COPY,
        "repo_root": str(repo_root),
        "project_id": bundle["project_id"],
        "project_slug": bundle["project_slug"],
        "yoke_version": bundle["yoke_version"],
        "source": source,
        "install_drift": {
            k: preflight["install_recovery"][k]
            for k in ("missing", "changed", "interrupted")
        },
        "skill_discovery_paths": list(bundle["skill_discovery_links"]),
        "files_written": written,
        "files_unchanged": len(hashes) - len(written),
        "files_pruned": pruned,
        "skill_discovery_written": discovery_written,
        "files_skipped_modified": skipped,
        git_boundary.REPORT_KEY: tracked_preserved,
        "files_preserved_unrendered": sorted(preserved_files),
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
        "file_line_managed_exceptions": file_line_exceptions,
        "strategy_files_written": strategy_written,
        "strategy_files_unchanged": strategy_unchanged,
        "strategy_files_preserved_edited": strategy_preserved,
        "project_policy_capabilities": (
            bundle.get("project_policy_capabilities") or {}
        ),
        "hooks_added": hooks_added,
        "hooks_removed": hooks_removed,
        hook_trust_report.REPORT_KEY: hook_trust,
        "git_hooks_removed": git_hooks_removed,
        clone_excludes.KEY: excludes,
        "managed_markdown_actions": managed_markdown_report["actions"],
        "managed_markdown_written": managed_markdown_report["written"],
        "settings_permissions_actions": settings_permissions_report["actions"],
        "settings_status_line_actions": settings_status_line_report["actions"],
        "cursor_permissions_actions": cursor_permissions_report["actions"],
        "created_settings_files": sorted(created_settings),
        "manifest": str(manifest_file),
        "machine_config_newly_registered": False,
        "warnings": warnings,
        "harness_health": preflight["harness_health"],
    }


__all__ = ["apply_bundle"]
