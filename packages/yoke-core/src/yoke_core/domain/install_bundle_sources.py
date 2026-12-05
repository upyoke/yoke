"""Standalone release source files the yoke-core wheel packages."""

from pathlib import Path

from yoke_contracts.executor_labels import CANONICAL_HARNESS_IDS
from yoke_core.domain.install_bundle import InstallBundleError


# The harness manifests ship in the packaged tree beside the source dirs.
HARNESS_MANIFEST_SOURCES = tuple(
    f"runtime/harness/{'claude' if harness == 'claude-code' else harness}/manifest.json"
    for harness in CANONICAL_HARNESS_IDS
)
INSTALL_BUNDLE_SOURCE_FILES = HARNESS_MANIFEST_SOURCES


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
