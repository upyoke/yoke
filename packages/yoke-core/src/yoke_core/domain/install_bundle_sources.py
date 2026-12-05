"""Standalone release source files the yoke-core wheel packages."""

from pathlib import Path

from yoke_contracts.project_contract.source_installed_views import (
    HARNESS_MANIFEST_SOURCES,
)
from yoke_core.domain.install_bundle import InstallBundleError


# The harness manifests ship in the packaged tree beside the source dirs.
INSTALL_BUNDLE_SOURCE_FILES = tuple(HARNESS_MANIFEST_SOURCES)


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
