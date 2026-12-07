"""Uninstall pass for ``yoke project uninstall`` (copy strategy only).

Removes the seeded contract files and strategy views the install record
names and strips the Claude and Cursor settings regions it seeded. A check
runs the same pass with every write skipped.
Source-link checkouts (the
Yoke source repo) refuse entirely: the dev layer there is the repo's
own tracked content, not an installed copy. Split from
:mod:`project_install`, which owns install/refresh and the apply core.
It retires only exclusive installer-owned checkout registration and folder
trust; a partial cleanup preserves unresolved ownership, the install record
in the common Git directory and the clone excludes that keep local views
ignored for a retry. Run from a linked worktree, it uninstalls the main
checkout that record describes. It removes only
untracked files: a path Git tracks is the project's and stays as it is, and
the run stages, commits and pushes nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from yoke_cli.project_install import clone_excludes, git_boundary
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import uninstall_lanes, uninstall_local_views
from yoke_cli.project_install import owned_cleanup
from yoke_cli.project_install import (
    cursor_permissions as cursor_permissions_layer,
)
from yoke_cli.project_install import (
    settings_permissions as settings_permissions_layer,
    settings_status_line as settings_status_line_layer,
)
from yoke_cli.project_install.files import (
    MODE_COPY,
    MODE_KEY,
    MODE_SOURCE_LINK,
)
from yoke_contracts.machine_config.checkout import main_checkout
from yoke_contracts.project_contract.install_manifest import remove_install_manifest
from yoke_cli.project_install.source_dev import (
    is_yoke_source_checkout,
    source_link_uninstall_refusal,
)


def uninstall(
    repo_root: str | Path | None = None,
    config_path: str | Path | None = None,
    *,
    remove_lanes: bool = False,
    check: bool = False,
) -> Dict[str, Any]:
    """Remove the installed layer and exclusive owned registration/folder trust.

    Copy-mode only. The source-checkout detection guard backstops the
    manifest mode so a legacy or hand-edited manifest can never
    authorize de-installing the source checkout; manifests without the
    mode key are copy manifests (pre-mode installed state).

    *check* runs this same pass as a dry run: every step decides what it
    would do and skips only its writes, so the report names exactly what
    the real run removes, preserves, refuses and warns about. It changes
    nothing.
    """
    from yoke_cli.project_install.install_recovery import PENDING_REL

    # The install record is one per repository, in its common Git directory,
    # and describes the main checkout: a linked worktree uninstalls that.
    root = main_checkout(files_layer.resolve_repo_root(repo_root))
    # The source checkout refuses before any manifest branch, so --check and
    # a manifestless real run name the same refusal.
    if is_yoke_source_checkout(root):
        raise source_link_uninstall_refusal(root)
    tracked = git_boundary.TrackedPaths.read(root)
    recorded = files_layer.load_manifest(root)
    manifest = (
        None if recorded is None else git_boundary.writable_manifest(recorded, tracked)
    )
    if manifest is None:
        from yoke_cli.project_install.registration_only_uninstall import (
            uninstall_registration,
        )

        return uninstall_registration(root, path=config_path, check=check)
    manifest_mode = manifest.get(MODE_KEY, MODE_COPY)
    if manifest_mode == MODE_SOURCE_LINK:
        raise source_link_uninstall_refusal(root)
    files_layer.assert_resolved_targets_within(
        root,
        [
            *dict(manifest.get("contract_files", {})),
            *dict(manifest.get("strategy_files", {})),
            PENDING_REL,
        ],
        context="project uninstall",
    )
    shared_scope = owned_cleanup.scope_reason(root, manifest, config_path)
    owned_excludes = manifest.get(clone_excludes.KEY, [])
    if not shared_scope:
        # Refuse an unwritable exclude file before anything changes.
        clone_excludes.remove(root, owned_excludes, check=True)
    # Lanes settle before anything changes: an open lane refuses here.
    lanes = uninstall_lanes.settle(
        root, remove=remove_lanes, check=check
    )
    warnings: List[str] = []
    warnings.extend(uninstall_lanes.kept_branches_warning(root, lanes["branches_kept"]))
    # Contract files: remove only installer-created files still byte-equal
    # to their seeded content; edited ones are preserved with a warning and
    # pre-existing files were never recorded, so they are never touched.
    contract_records = dict(manifest.get("contract_files") or {})
    contract_removed, contract_skipped, contract_absent, contract_warnings = (
        remove_manifest_files(root, contract_records, check=check)
    )
    warnings.extend(contract_warnings)
    # A tracked settings file lost these records in the manifest view above.
    settings_status_line_removed = (
        settings_status_line_layer.remove_settings_status_line(
            root,
            manifest.get(settings_status_line_layer.STATUS_LINE_MANIFEST_KEY),
            check=check,
        )
    )
    settings_permissions_removed = (
        settings_permissions_layer.remove_settings_permissions(
            root,
            manifest.get("settings_permissions"),
            check=check,
            cleared_fields=(
                (settings_status_line_layer.STATUS_LINE_FIELD,)
                if settings_status_line_removed["removed"]
                else ()
            ),
        )
    )
    cursor_permissions_removed = cursor_permissions_layer.remove_cursor_permissions(
        root,
        manifest.get(cursor_permissions_layer.MANIFEST_KEY),
        check=check,
    )
    # Strategy views are planning content: only a view this install recorded
    # creating and that still matches its render leaves, with a complete cleanup.
    strategy_records = dict(manifest.get("strategy_files") or {})
    strategy_removed: List[str] = []
    local_cleanup = owned_cleanup.cleanup(
        root,
        manifest,
        config_path,
        check=check,
        retiring=tuple(Path(lane) for lane in lanes["removed"]),
    )
    if shared_scope:
        local_cleanup["complete"] = False
        warnings.append(
            f"project_uninstall_{shared_scope}: Clone excludes may serve other checkouts; resolve sharing or checkout identity, then rerun project uninstall."
        )
    # One refusal per reason: every harness row repeats the registration's.
    reasons = {f"project_uninstall_{shared_scope}"} if shared_scope else set()
    for row in [local_cleanup["registration"], *local_cleanup["trust"]]:
        code = f"project_uninstall_{row['reason']}"
        if row["status"] in {"preserved", "failed"} and code not in reasons:
            reasons.add(code)
            warnings.append(f"{code}: {row['recovery']}")
    if not check:
        (root / PENDING_REL).unlink(missing_ok=True)
    board_views_removed: List[str] = []
    # Excludes go only with a complete cleanup: a partial one keeps the
    # record and the excludes for its retry, and the views stay excluded.
    excludes_removed: List[str] = []
    if local_cleanup["complete"]:
        excludes_removed = clone_excludes.remove(root, owned_excludes, check=check)
        # Dropping the excludes would expose the generated board views.
        board_views_removed = uninstall_local_views.remove_board_views(root, check=check)
        strategy_removed = remove_manifest_files(root, {
            rel: strategy_records[rel]
            for rel in uninstall_local_views.removable_strategy_views(root, manifest)
        }, check=check)[0]
        if not check:
            remove_install_manifest(root)
        # A check still has its excludes, so it reads Git's view without them.
        warnings.extend(uninstall_local_views.kept_warnings(
            root,
            removed=[PENDING_REL, *contract_removed, *board_views_removed, *strategy_removed],
            excludes=clone_excludes.remaining(root, owned_excludes) if check else None,
        ))
    report = {
        "operation": "uninstall-check" if check else "uninstall",
        MODE_KEY: MODE_COPY,
        "repo_root": str(root),
        "contract_files_removed": contract_removed,
        "contract_files_preserved_modified": contract_skipped,
        "contract_files_already_absent": contract_absent,
        "strategy_files_removed": strategy_removed,
        "strategy_files_preserved": sorted(set(strategy_records) - set(strategy_removed)),
        "board_views_removed": board_views_removed,
        "settings_permissions_removed": settings_permissions_removed,
        "settings_status_line_removed": settings_status_line_removed,
        "cursor_permissions_removed": cursor_permissions_removed,
        git_boundary.REPORT_KEY: _tracked_records(recorded, manifest),
        "clone_excludes_removed": excludes_removed,
        "lanes_removed": lanes["removed"],
        "lane_branches_kept": lanes["branches_kept"],
        "local_cleanup": local_cleanup,
        "outcome": "complete" if local_cleanup["complete"] else "partial",
        "manifest_removed": local_cleanup["complete"],
        "warnings": warnings,
    }
    return report


__all__ = ["uninstall"]


def _tracked_records(recorded: Dict[str, Any], view: Dict[str, Any]) -> List[str]:
    """Recorded paths left in place because Git now tracks them."""
    kept: set[str] = set()
    for key, section in recorded.items():
        if isinstance(section, dict) and isinstance(view.get(key), dict):
            kept.update(rel for rel in section if rel not in view[key])
    return sorted(kept)


def remove_manifest_files(
    repo_root: Path, files: dict[str, str], *, check: bool = False
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Uninstall pass over manifest files.

    Returns (removed, skipped_modified, already_absent, warnings); *check*
    returns the same and deletes nothing.
    """
    files_layer.assert_resolved_targets_within(
        repo_root,
        files,
        context="manifest-owned file removal",
    )
    removed: list[str] = []
    skipped: list[str] = []
    absent: list[str] = []
    warnings: list[str] = []
    for rel in sorted(files):
        target = repo_root / rel
        if not target.is_file():
            absent.append(rel)
            continue
        try:
            current = target.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            current = None
        if current is None or files_layer.sha256_text(current) != files[rel]:
            skipped.append(rel)
            warnings.append(
                f"{rel} has local modifications; preserved (delete manually "
                "if unwanted)"
            )
            continue
        if not check:
            target.unlink()
            files_layer.remove_empty_parents(repo_root, rel)
        removed.append(rel)
    return removed, skipped, absent, warnings
