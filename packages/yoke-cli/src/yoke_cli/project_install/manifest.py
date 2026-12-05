"""Validation for mutation-bearing project install manifest fields."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

from yoke_cli.project_install.clone_excludes import KEY as CLONE_EXCLUDES_KEY, validate_entries
from yoke_cli.project_install.files import (
    MANIFEST_SCHEMA,
    MODE_COPY,
    MODE_KEY,
    MODE_SOURCE_LINK,
)
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_contracts.cursor_permissions import CURSOR_PERMISSIONS_MANIFEST_KEY
from yoke_cli.project_install.settings_status_line import (
    STATUS_LINE_MANIFEST_KEY,
)
from yoke_contracts.project_contract.install_policy import (
    FORBIDDEN_CONTRACT_RELATIVE_PATHS,
)
from yoke_contracts.project_contract.strategy_docs_paths import (
    slug_from_view_path,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _path_map(manifest: dict[str, Any], key: str, *, source: str) -> dict[str, str]:
    if key not in manifest:
        return {}
    value = manifest[key]
    if not isinstance(value, dict):
        raise ProjectInstallError(
            f"{source} field {key!r} must be an object of path-to-sha256 entries"
        )
    for raw_path, digest in value.items():
        if not isinstance(raw_path, str) or not raw_path:
            raise ProjectInstallError(
                f"{source} field {key!r} contains a non-string or empty path"
            )
        if not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest):
            raise ProjectInstallError(
                f"{source} field {key!r} path {raw_path!r} must carry a "
                "lowercase sha256 digest"
            )
    return value


def _contract_path_is_safe(raw: str) -> bool:
    forbidden_suffixes = {
        path.removeprefix(".yoke")
        for path in FORBIDDEN_CONTRACT_RELATIVE_PATHS
    }
    path = Path(raw)
    root = path.parts[0] if path.parts else ""
    return bool(
        raw
        and not path.is_absolute()
        and ".." not in path.parts
        and root == ".yoke"
        and not any(
            raw == root + suffix or raw.startswith(root + suffix + "/")
            for suffix in forbidden_suffixes
        )
    )


def _assert_safe_contract_paths(paths: Iterable[str], source: str) -> None:
    for raw in paths:
        if not _contract_path_is_safe(raw):
            raise ProjectInstallError(
                compose_refusal(
                    f"{source} names an unsafe contract path {raw!r}: contract "
                    "paths stay under .yoke/ and never name runtime or state files",
                    recovery=(
                        f"remove the {raw!r} entry from contract_files in {source}, "
                        "then rerun the command"
                    ),
                )
            )


def _assert_safe_strategy_paths(paths: Iterable[str], source: str) -> None:
    for raw in paths:
        if not _strategy_path_is_safe(raw):
            raise ProjectInstallError(
                compose_refusal(
                    f"{source} names an unsafe strategy path {raw!r}: strategy "
                    "paths are canonical .yoke rendered views",
                    recovery=(
                        f"remove the {raw!r} entry from strategy_files in {source}, "
                        "then rerun the command"
                    ),
                )
            )


def _strategy_path_is_safe(raw: str) -> bool:
    path = Path(raw)
    return bool(
        raw
        and not path.is_absolute()
        and ".." not in path.parts
        and slug_from_view_path(raw) is not None
    )


def validate_manifest(manifest: Any, *, source: str = "install manifest") -> None:
    """Validate every owned schema-1 field before any mutation."""
    if not isinstance(manifest, dict):
        raise ProjectInstallError(f"{source} must contain a JSON object")
    schema = manifest.get("manifest_schema")
    if schema != MANIFEST_SCHEMA:
        raise ProjectInstallError(
            f"{source} has manifest_schema {schema!r}; this CLI build understands "
            f"{MANIFEST_SCHEMA} — upgrade the CLI (rerun the public installer) "
            "or delete the manifest and reinstall"
        )
    contracts = _path_map(manifest, "contract_files", source=source)
    strategies = _path_map(manifest, "strategy_files", source=source)
    _assert_safe_contract_paths(contracts, source)
    _assert_safe_strategy_paths(strategies, source)
    created_views = manifest.get("created_strategy_files", [])
    if not isinstance(created_views, list) or any(
        not isinstance(path, str) or path not in strategies for path in created_views
    ):
        raise ProjectInstallError(
            f"{source} created_strategy_files must name only recorded strategy_files"
        )
    settings_permissions = manifest.get("settings_permissions", {})
    if not isinstance(settings_permissions, dict):
        raise ProjectInstallError(
            f"{source} settings_permissions must be an object"
        )
    status_line = manifest.get(STATUS_LINE_MANIFEST_KEY, {})
    if not isinstance(status_line, dict):
        raise ProjectInstallError(
            f"{source} {STATUS_LINE_MANIFEST_KEY} must be an object"
        )
    cursor_permissions = manifest.get(CURSOR_PERMISSIONS_MANIFEST_KEY, {})
    if not isinstance(cursor_permissions, dict) or not all(
        isinstance(rel, str) and rel and isinstance(record, dict)
        for rel, record in cursor_permissions.items()
    ):
        raise ProjectInstallError(
            f"{source} {CURSOR_PERMISSIONS_MANIFEST_KEY} must map Cursor config "
            "paths to record objects"
        )
    mode = manifest.get(MODE_KEY, MODE_COPY)
    if mode not in (MODE_COPY, MODE_SOURCE_LINK):
        raise ProjectInstallError(f"{source} has unknown mode {mode!r}")
    if "yoke_version" in manifest and (
        not isinstance(manifest["yoke_version"], str) or not manifest["yoke_version"]
    ):
        raise ProjectInstallError(f"{source} yoke_version must be a non-empty string")
    if "project_id" in manifest and (
        isinstance(manifest["project_id"], bool)
        or not isinstance(manifest["project_id"], int)
        or manifest["project_id"] <= 0
    ):
        raise ProjectInstallError(f"{source} project_id must be a positive integer")
    if "project_slug" in manifest and (
        not isinstance(manifest["project_slug"], str) or not manifest["project_slug"]
    ):
        raise ProjectInstallError(f"{source} project_slug must be a non-empty string")
    validate_entries(manifest.get(CLONE_EXCLUDES_KEY, []), source=source)


__all__ = [
    "validate_manifest",
]
