"""Standalone release source files and installed harness manifest destinations."""

from pathlib import Path

from yoke_contracts.project_contract.source_installed_views import (
    HARNESS_MANIFEST_SOURCES,
    harness_manifest_view,
)
from yoke_core.domain.install_bundle import InstallBundleError


# The authored project-agnostic doctrine body every managed project's
# AGENTS.md block carries. The root AGENTS.md block is rendered from it
# (``yoke_core.tools.render_project_rules_block``), so the wheel build reads
# no repo-root file.
PROJECT_RULES_SOURCE = "runtime/harness/project-rules.md"

INSTALL_BUNDLE_SOURCE_FILES = (PROJECT_RULES_SOURCE, *HARNESS_MANIFEST_SOURCES)


class InstallBundleTreeError(InstallBundleError):
    """A release source cannot be materialized; the message teaches recovery."""


def source_file_bytes(source: Path) -> bytes:
    """Release bytes of one bundle source file, byte-identical to the source."""
    try:
        return source.read_bytes()
    except OSError as exc:
        raise InstallBundleTreeError(
            f"install_bundle_source_unreadable: {source}. "
            "Restore this release's bundle source file and retry."
        ) from exc


def harness_manifest_files(root: Path) -> list[dict[str, str]]:
    """Publish renderer-owned release bytes through the existing managed files list."""
    entries = []
    for rel in HARNESS_MANIFEST_SOURCES:
        try:
            content = source_file_bytes(root / rel).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InstallBundleTreeError(
                f"install_bundle_manifest_invalid_encoding: {root / rel}. "
                "Restore this release's UTF-8 harness manifest and retry."
            ) from exc
        entries.append(
            {
                "path": harness_manifest_view(rel),
                "content": content,
            }
        )
    return entries
