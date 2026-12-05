"""Project install-bundle rendering — server side of ``yoke project install``.

``GET /v1/projects/{project_id}/install-bundle`` serves :func:`build_bundle`:
the settings a project install seeds, rendered deterministically from the
``projects`` row and the project's strategy documents
(:mod:`yoke_core.domain.install_bundle_project`).

Agents, the ``yoke`` skill, docs and harness manifests are not bundle
content: they ship inside the yoke-core wheel's packaged tree
(:func:`packaged_tree_root`, built from :data:`INSTALL_BUNDLE_SOURCE_DIRS`)
and the skill and agents install once per machine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from yoke_contracts.engine_version import (
    UNRESOLVED_SCM_FALLBACK_VERSION,
    installed_engine_version,
)
from yoke_contracts.install_binding import source_checkout_root
from yoke_contracts.project_contract.install_bundle import BUNDLE_SCHEMA
from yoke_contracts.project_contract.installed_layer import CANONICAL_SKILLS_DEST
from yoke_contracts.packs import PACKS_SOURCE
from yoke_contracts.project_contract import source_installed_views

# Server-tree source dirs (relative to the tree root) the yoke-core wheel
# packages: the machine skill and agent install and the docs readers use them.
SKILLS_SOURCE = CANONICAL_SKILLS_DEST
CLAUDE_AGENTS_SOURCE = "runtime/harness/claude/agents"
CODEX_AGENTS_SOURCE = "runtime/harness/codex/agents"
CURSOR_AGENTS_SOURCE = "runtime/harness/cursor/agents"
DOCS_SOURCE = source_installed_views.DOCS_SOURCE
DOCS_DEST = source_installed_views.DOCS_VIEW

INSTALL_BUNDLE_SOURCE_DIRS = (
    SKILLS_SOURCE,
    CLAUDE_AGENTS_SOURCE,
    CODEX_AGENTS_SOURCE,
    CURSOR_AGENTS_SOURCE,
    PACKS_SOURCE,
    DOCS_SOURCE,
)

_JUNK_DIR_NAMES = frozenset({"__pycache__"})
_JUNK_FILE_NAMES = frozenset({".DS_Store"})
_JUNK_FILE_SUFFIXES = (".pyc", ".pyo")


def is_bundle_junk_path(path: Path) -> bool:
    """True for cache/junk artifacts every bundle surface must skip."""
    if any(part in _JUNK_DIR_NAMES for part in path.parts):
        return True
    if path.name in _JUNK_FILE_NAMES:
        return True
    return path.name.endswith(_JUNK_FILE_SUFFIXES)


class InstallBundleError(RuntimeError):
    """The install bundle cannot be rendered; message names the repair."""


class ProjectNotFoundError(InstallBundleError):
    """The requested project id has no ``projects`` row."""


def yoke_version() -> str:
    """Installed engine version, or the shared unresolved-source fallback."""
    return installed_engine_version() or UNRESOLVED_SCM_FALLBACK_VERSION


def server_tree_root() -> Path:
    """Install-bundle tree root: a declared override, the source checkout this
    module runs from, or the tree the yoke-core wheel build packaged."""
    import os

    declared = os.environ.get("YOKE_SERVER_TREE_ROOT", "").strip()
    if declared:
        root = Path(declared)
        if not root.is_dir():
            raise InstallBundleError(
                f"YOKE_SERVER_TREE_ROOT is set but is not a directory: {declared}"
            )
        return root
    checkout = source_checkout_root(__file__)
    return checkout if checkout is not None else packaged_tree_root()


def packaged_tree_root() -> Path:
    from importlib import resources

    try:
        root = resources.files("yoke_core.install_bundle_tree")
    except ModuleNotFoundError as exc:
        raise InstallBundleError(
            "packaged install-bundle source tree is absent: only a built "
            "yoke-core wheel carries it; a source checkout serves its own sources"
        ) from exc
    try:
        path = Path(root)
    except TypeError as exc:
        raise InstallBundleError(
            "packaged install-bundle source tree is not filesystem-backed"
        ) from exc
    if not path.is_dir():
        raise InstallBundleError(
            f"packaged install-bundle source tree is missing: {path}"
        )
    return path


def build_bundle(project_id: int, conn) -> Dict[str, Any]:
    """Render the deterministic project-bound install bundle."""
    from yoke_core.domain.install_bundle_project import build_project_bundle

    return build_project_bundle(project_id, conn)


__all__ = [
    "BUNDLE_SCHEMA",
    "INSTALL_BUNDLE_SOURCE_DIRS",
    "is_bundle_junk_path",
    "InstallBundleError",
    "ProjectNotFoundError",
    "build_bundle",
    "packaged_tree_root",
    "server_tree_root",
    "yoke_version",
]
