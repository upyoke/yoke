"""Managed-markdown + permissions layers of the install bundle.

Split out of :mod:`install_bundle` so the bundle renderer stays within its
size budget. Owns the repo-root doctrine source files, the managed-markdown
block set a managed project installs, and the Claude permissions region.

The doctrine block body is the server tree's authored
``runtime/harness/project-rules.md``. This repo's own root AGENTS.md block is
rendered from that same file, so there is one source for the shipped agnostic
doctrine and the wheel build reads no repo-root file.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from yoke_contracts.project_contract.managed_block import (
    MANAGED_BLOCK_BEGIN,
    MANAGED_BLOCK_END,
)
from yoke_core.domain.install_bundle import (
    DOCS_SOURCE,
    InstallBundleError,
    _read_text,
)
from yoke_core.domain.install_bundle_sources import PROJECT_RULES_SOURCE


def managed_bundle_keys(root: Path) -> Dict[str, Any]:
    """The managed-markdown and managed ``.claude/settings.json`` regions."""
    return {
        "managed_markdown": _managed_markdown(root),
        "claude_settings_permissions": _claude_settings_permissions(),
        "claude_settings_status_line": _claude_settings_status_line(),
    }


def _managed_markdown(root: Path) -> Dict[str, Any]:
    """Managed-markdown blocks + install targets for a managed project.

    All supported harnesses load the canonical AGENTS.md natively.
    """
    return {
        "blocks": {
            "doctrine": _doctrine_block(root),
        },
        "targets": [
            {"path": "AGENTS.md", "block": "doctrine"},
        ],
    }


def _doctrine_block(root: Path) -> str:
    """The project-agnostic authored doctrine body.

    Generated schema/API context belongs to session orientation, not this
    auto-loaded file, so project-owned additions retain ample harness headroom.
    """
    return doctrine_body(root / PROJECT_RULES_SOURCE)


def doctrine_body(path: Path) -> str:
    """Read the authored doctrine body the managed AGENTS.md block carries."""
    text = _read_text(path)
    if text is None:
        raise InstallBundleError(
            f"managed-markdown doctrine source is missing or non-text: {path}. "
            "Restore it from this release and retry."
        )
    body = text.strip("\n")
    if not body or MANAGED_BLOCK_BEGIN in body or MANAGED_BLOCK_END in body:
        raise InstallBundleError(
            f"managed-markdown doctrine source must hold one non-empty block "
            f"body without managed-block markers: {path}. Restore it from "
            "this release and retry."
        )
    return body


def docs_bundle_files(root: Path) -> List[Dict[str, str]]:
    """The universal Yoke docs, shipped as yoke-authoritative ``files`` entries.

    Authored under ``docs/public/`` (``DOCS_SOURCE``); installed projects
    receive them at ``.yoke/docs/`` (``DOCS_DEST``) so skills/agents that
    cite ``.yoke/docs/...`` resolve. Overwrite-on-refresh and prune like
    every other authored bundle file.
    """
    from yoke_core.domain.install_bundle import (
        DOCS_DEST,
        is_bundle_junk_path,
    )

    source = root / DOCS_SOURCE
    if not source.is_dir():
        raise InstallBundleError(
            f"docs source dir is missing from the server tree: {source}"
        )
    from yoke_core.domain.install_bundle import validate_docs_for_bundle
    from yoke_core.domain.install_bundle_docs_validation import public_corpus_files

    validate_docs_for_bundle(root)
    entries: List[Dict[str, str]] = []
    for path in public_corpus_files(source):
        if is_bundle_junk_path(path):
            continue
        content = _read_text(path)
        if content is None:
            raise InstallBundleError(f"docs source is missing or non-text: {path}")
        rel = path.relative_to(source).as_posix()
        entries.append({"path": f"{DOCS_DEST}/{rel}", "content": content})
    return entries


def _claude_settings_permissions() -> Dict[str, Any]:
    """The permissions region a managed project's .claude/settings.json needs.

    Single source: the Claude substrate renderer's permission contract. Without
    these a fresh project prompts on every Bash/Edit/Monitor call.
    """
    from yoke_core.domain.agents_render_claude import CLAUDE_PERMISSIONS

    return {
        "allow": list(CLAUDE_PERMISSIONS["allow"]),
        "auto_memory_enabled": False,
    }


def _claude_settings_status_line() -> Dict[str, Any]:
    """The status line an installed project needs to attest served context.

    Single source: the Claude substrate renderer, so the command a customer
    project runs and the one this repo runs cannot drift.
    """
    from yoke_core.domain.agents_render_claude import CLAUDE_STATUS_LINE

    return dict(CLAUDE_STATUS_LINE)


__all__ = [
    "doctrine_body",
    "managed_bundle_keys",
]
