"""Source-link setup for ``yoke dev setup``.

The Yoke source checkout IS the bundle source, so it receives no installed
copy: no ``.yoke/docs``, no harness views, no project hook or permission
files. Its harness hooks, the ``yoke`` skill and the named agents come from
the per-machine install, like every other checkout. ``source-link`` owns
only what this checkout still needs locally:

1. Claude settings — Yoke's tool permissions, status line and auto-memory
   default, seeded into the excluded ``.claude/settings.local.json`` by the
   same layers ``yoke project install`` uses.
2. Contract seeding — the seed-if-missing pass copy mode uses; the Yoke
   repo tracks its own contract files, so this is normally a no-op.
3. Manifest — ``.yoke/install-manifest.json`` with ``"mode": "source-link"``.
   ``refresh`` re-runs the same repair; ``uninstall`` refuses.

No bundle fetch ever happens in source-link mode, and normal ``yoke project
install`` does not enter this branch. Detection marker: ``pyproject.toml``
declaring ``name = "yoke"`` plus a ``runtime/harness/`` tree.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.runtime_ports.project_install_files import get_project_install_files
from yoke_contracts.runtime_ports.settings_permissions import get_settings_permissions
from yoke_contracts.runtime_ports.settings_status_line import get_settings_status_line

files_layer = get_project_install_files()
status_line_layer = get_settings_status_line()
MODE_COPY = files_layer.MODE_COPY
MODE_KEY = files_layer.MODE_KEY
MODE_SOURCE_LINK = files_layer.MODE_SOURCE_LINK

# Display name used for in-checkout contract rendering; the detection
# guard already pins the package name to "yoke".
SOURCE_DISPLAY_NAME = "Yoke"

SETTINGS_PERMISSIONS_KEY = "settings_permissions"
SETTINGS_STATUS_LINE_KEY = status_line_layer.STATUS_LINE_MANIFEST_KEY

# Manifest keys the source-link writer owns; anything else found in an
# existing manifest is carried forward verbatim on rewrite. Keys no writer
# owns any more are listed so a rewrite drops them.
_SOURCE_LINK_OWNED_KEYS = frozenset(
    {
        "manifest_schema",
        "yoke_version",
        MODE_KEY,
        "contract_files",
        SETTINGS_PERMISSIONS_KEY,
        SETTINGS_STATUS_LINE_KEY,
        "symlinks",
        "materialized_files",
        "cursor_permissions",
    }
)


def is_yoke_source_checkout(root: Path) -> bool:
    """True iff *root* is a Yoke source checkout (or linked worktree)."""
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        return False
    try:
        text = pyproject.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return 'name = "yoke"' in text and (root / "runtime" / "harness").is_dir()


def resolve_mode(root: Path, explicit: Optional[str]) -> Tuple[str, str]:
    """Resolve product install mode while handing source checkouts to dev setup."""
    is_source = is_yoke_source_checkout(root)
    if explicit == MODE_SOURCE_LINK or is_source:
        target = "this Yoke source checkout" if is_source else str(root)
        raise ProjectInstallError(
            f"source-link setup for {target} is owned by `yoke dev setup`; "
            "normal `yoke project install` always uses the product copy "
            "strategy for external project repos"
        )
    if explicit == MODE_COPY:
        return MODE_COPY, "explicit --copy"
    return MODE_COPY, "external project repo"


def _assert_no_symlinked_parent(target_root: Path, rel: str) -> None:
    symlink = first_symlink_component(target_root, target_root / rel)
    if symlink is not None:
        raise ProjectInstallError(
            f"source-link materialized file {rel!r} crosses symlinked parent "
            f"{symlink}; replace that directory link with a real directory"
        )


def install_source_link(
    repo_root: Path,
    *,
    operation: str = "install",
    config_path: str | Path | None = None,
) -> Dict[str, Any]:
    """Apply the source-link strategy to *repo_root* (no bundle, no fetch)."""
    from yoke_core.domain import project_contract
    from yoke_core.domain.install_bundle import yoke_version
    from yoke_core.domain.install_bundle_managed import (
        claude_settings_permissions_region,
        claude_settings_status_line_region,
    )

    old_manifest = files_layer.load_manifest(repo_root) or {}
    warnings: list[str] = []
    git_hooks_removed = files_layer.remove_retired_git_hooks(
        repo_root, manifest=old_manifest, warnings=warnings
    )
    permissions_record, permissions_report = (
        get_settings_permissions().apply_settings_permissions(
            repo_root,
            claude_settings_permissions_region(),
            old_manifest.get(SETTINGS_PERMISSIONS_KEY),
        )
    )
    status_line_record, status_line_report = (
        status_line_layer.apply_settings_status_line(
            repo_root,
            claude_settings_status_line_region(),
            old_manifest.get(SETTINGS_STATUS_LINE_KEY),
        )
    )

    # Same seed-if-missing pass copy-mode runs — the Yoke repo tracks
    # its own contract files, so this normally reports them all existing.
    contract_entries = project_contract.bundle_contract_files(SOURCE_DISPLAY_NAME)
    files_layer.assert_safe_contract_paths(entry["path"] for entry in contract_entries)
    contract_map, contract_written, contract_existing, contract_adopted = (
        files_layer.apply_contract_files(
            repo_root,
            contract_entries,
            dict(old_manifest.get("contract_files") or {}),
        )
    )

    manifest = {
        key: value
        for key, value in old_manifest.items()
        if key not in _SOURCE_LINK_OWNED_KEYS
    }
    manifest.update(
        {
            "manifest_schema": files_layer.MANIFEST_SCHEMA,
            "yoke_version": yoke_version(),
            MODE_KEY: MODE_SOURCE_LINK,
            "contract_files": contract_map,
            SETTINGS_PERMISSIONS_KEY: permissions_record,
            SETTINGS_STATUS_LINE_KEY: status_line_record,
        }
    )
    manifest_file = files_layer.write_manifest(repo_root, manifest)
    return {
        "operation": operation,
        MODE_KEY: MODE_SOURCE_LINK,
        "repo_root": str(repo_root),
        "yoke_version": manifest["yoke_version"],
        "source": "in-checkout",
        "git_hooks_removed": git_hooks_removed,
        "actions": permissions_report["actions"] + status_line_report["actions"],
        "contract_files_written": contract_written,
        "contract_files_existing": contract_existing,
        "contract_files_adopted": contract_adopted,
        "manifest": str(manifest_file),
        "machine_config_newly_registered": False,
        "warnings": warnings,
    }


__all__ = [
    "SOURCE_DISPLAY_NAME",
    "install_source_link",
    "is_yoke_source_checkout",
    "resolve_mode",
]
