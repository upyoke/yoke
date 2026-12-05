"""Shared fake-bundle builders for the project-install test files.

Filename omits the ``test_`` prefix so pytest does not collect it. The
fake bundle mirrors the frozen install-bundle contract shape without any
network or DB dependency.
"""

from __future__ import annotations

from typing import Any, Dict

from yoke_contracts.project_contract.install_bundle import BUNDLE_SCHEMA

from yoke_core.domain.project_contract import (
    CATEGORY_PROJECT_POLICY,
    SEED_IF_MISSING,
)
from yoke_core.domain.project_install_strategy import STRATEGY_INSTALL_POLICY
from yoke_core.domain.strategy_docs_header import render_file_text
from yoke_core.domain.strategy_docs_paths import strategy_view_rel_path

# Sentinels: build a bundle WITHOUT the project_contract_files /
# strategy_files keys (the shapes pre-contract / pre-strategy servers emit).
OMIT_CONTRACT = object()
OMIT_STRATEGY = object()


def contract_entry(path: str, content: str) -> Dict[str, str]:
    return {
        "path": path,
        "content": content,
        "install_policy": SEED_IF_MISSING,
        "category": CATEGORY_PROJECT_POLICY,
    }


def strategy_entry(
    slug: str,
    body: str,
    updated_at: str = "2026-06-10T00:00:00Z",
) -> Dict[str, str]:
    """One db-render strategy bundle entry with a real CAS header."""
    return {
        "path": strategy_view_rel_path(slug),
        "content": render_file_text(slug, updated_at, body),
        "install_policy": STRATEGY_INSTALL_POLICY,
    }


DEFAULT_CONTRACT_FILES = [
    contract_entry(".yoke/lint-config", "lint_main_commit=deny\n"),
    contract_entry(".yoke/board-art", "## Master Map\n"),
    contract_entry(".yoke/runbooks/deploy.md", "# Deploy\n"),
]


def make_bundle(
    *,
    bundle_schema: int = BUNDLE_SCHEMA,
    contract: Any = None,
    strategy: Any = None,
) -> Dict[str, Any]:
    """Fake bundle; ``contract=OMIT_CONTRACT`` / ``strategy=OMIT_STRATEGY``
    drop the matching key entirely (pre-feature server shapes)."""
    bundle = {
        "bundle_schema": bundle_schema,
        "yoke_version": "9.9.9",
        "project_id": 7,
        "project_slug": "demo",
        "project_contract_files": (
            DEFAULT_CONTRACT_FILES if contract is None else contract
        ),
        "strategy_files": [] if strategy is None else strategy,
    }
    if contract is OMIT_CONTRACT:
        del bundle["project_contract_files"]
    if strategy is OMIT_STRATEGY:
        del bundle["strategy_files"]
    return bundle


__all__ = [
    "DEFAULT_CONTRACT_FILES",
    "OMIT_CONTRACT",
    "OMIT_STRATEGY",
    "contract_entry",
    "make_bundle",
    "strategy_entry",
]
