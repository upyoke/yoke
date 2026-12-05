"""Tests for the install bundle's Claude settings regions and packaged tree."""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_core.domain.agents_render_claude import CLAUDE_PERMISSIONS, CLAUDE_STATUS_LINE
from yoke_core.domain.install_bundle_managed import managed_bundle_keys
from yoke_core.domain.install_bundle_tree_build import write_tree


REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def packaged_root(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("wheel") / "install_bundle_tree"
    write_tree(target_root=REPO_ROOT, dest=root)
    return root


def test_bundle_seeds_only_the_claude_settings_regions() -> None:
    keys = managed_bundle_keys()

    assert set(keys) == {"claude_settings_permissions", "claude_settings_status_line"}
    assert keys["claude_settings_permissions"] == {
        "allow": list(CLAUDE_PERMISSIONS["allow"]),
        "auto_memory_enabled": False,
    }
    assert keys["claude_settings_status_line"] == dict(CLAUDE_STATUS_LINE)


def test_packaged_tree_carries_no_managed_rules(packaged_root) -> None:
    assert not (packaged_root / "AGENTS.md").exists()
    assert not (packaged_root / "runtime/harness/project-rules.md").exists()
    assert (packaged_root / "docs/public/agents/rules.md").is_file()


def test_packaged_tree_excludes_repo_internal_teaching(packaged_root) -> None:
    markers = (
        "## Yoke repository",
        "origin/cla-signatures",
        "yoke-hosted-stage-consumer-bound",
    )
    offenders = []
    for path in packaged_root.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        found = [marker for marker in markers if marker in text]
        if found:
            offenders.append((path.relative_to(packaged_root).as_posix(), found))
    assert offenders == [], (
        f"repo-internal teaching reached the packaged tree: {offenders}"
    )
