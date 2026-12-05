"""Installed-layout paths and the Yoke source files they come from.

An installed project receives the public docs at ``.yoke/docs`` and each
harness manifest at ``.yoke/harness/<harness>/manifest.json``. A Yoke source
checkout has no copies at those paths: it keeps only the sources. Teaching
that names an installed path is checked against the source that path comes
from (:func:`view_source`).
"""

from __future__ import annotations

from pathlib import Path

from yoke_contracts.executor_labels import CANONICAL_HARNESS_IDS

DOCS_SOURCE = "docs/public"
DOCS_VIEW = ".yoke/docs"
HARNESS_MANIFEST_SOURCES = tuple(
    f"runtime/harness/{'claude' if harness == 'claude-code' else harness}/manifest.json"
    for harness in CANONICAL_HARNESS_IDS
)


def harness_manifest_view(source_rel: str) -> str:
    """The installed path a harness manifest source lands at."""
    return source_rel.replace("runtime/harness/", ".yoke/harness/", 1)


def view_source(rel: str) -> str:
    """The committed source the installed path ``rel`` comes from, else ``rel``."""
    if rel.startswith(f"{DOCS_VIEW}/"):
        return f"{DOCS_SOURCE}/{rel.removeprefix(f'{DOCS_VIEW}/')}"
    for source in HARNESS_MANIFEST_SOURCES:
        if rel == harness_manifest_view(source):
            return source
    return rel


def view_or_source_present(root: Path, rel: str) -> bool:
    """Whether ``rel`` or the source it comes from exists under ``root``."""
    return any((root / path).is_file() for path in (rel, view_source(rel)))


__all__ = [
    "DOCS_SOURCE",
    "DOCS_VIEW",
    "HARNESS_MANIFEST_SOURCES",
    "harness_manifest_view",
    "view_or_source_present",
    "view_source",
]
