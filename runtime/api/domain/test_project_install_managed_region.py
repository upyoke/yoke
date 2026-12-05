"""End-to-end managed-region install: rules blocks + settings permissions.

Exercises the full bundle_apply / uninstall wiring with a synthetic bundle
carrying the ``managed_markdown`` and ``claude_settings_permissions`` keys.
"""

from __future__ import annotations

import json

import pytest

from yoke_cli.project_install import runner as project_install
from yoke_cli.project_install.runner import apply_bundle
from yoke_core.domain.project_install_test_helpers import make_bundle
from yoke_cli.project_install.managed_markdown import MANAGED_BLOCK_BEGIN
from yoke_contracts.project_contract.install_manifest import install_manifest_path
from runtime.api.domain.project_install_test_support import git_checkout

_LOCAL = ".claude/settings.local.json"


@pytest.fixture()
def repo(tmp_path):
    root = git_checkout(tmp_path / "repo")
    return root


def _manifest(repo) -> dict:
    return json.loads(install_manifest_path(repo).read_text(encoding="utf-8"))


def _settings(repo) -> dict:
    return json.loads((repo / _LOCAL).read_text(encoding="utf-8"))


def _bundle() -> dict:
    bundle = make_bundle()
    bundle["managed_markdown"] = {
        "blocks": {
            "doctrine": "# Yoke doctrine\n\nWorktree discipline etc.",
        },
        "targets": [
            {"path": "AGENTS.md", "block": "doctrine"},
        ],
    }
    bundle["claude_settings_permissions"] = {
        "allow": ["Bash", "Write(**)", "Edit(**)", "Read(*)", "Monitor"],
        "auto_memory_enabled": False,
    }
    return bundle


def test_install_creates_rules_and_permissions(repo) -> None:
    report = apply_bundle(repo, _bundle(), source="test")

    for rel in ("AGENTS.md",):
        assert MANAGED_BLOCK_BEGIN in (repo / rel).read_text(encoding="utf-8")
    assert "Yoke doctrine" in (repo / "AGENTS.md").read_text(encoding="utf-8")

    settings = _settings(repo)
    assert "Monitor" in settings["permissions"]["allow"]
    assert settings["autoMemoryEnabled"] is False
    team = json.loads((repo / ".claude/settings.json").read_text(encoding="utf-8"))
    assert "hooks" in team and "permissions" not in team  # team file holds hooks only

    man = _manifest(repo)
    assert set(man["managed_markdown"]) == {"AGENTS.md"}
    assert man["managed_markdown"]["AGENTS.md"]["file_created"] is True
    assert "Monitor" in man["settings_permissions"]["rendered_allow"]

    assert any(
        "Created: AGENTS.md" in line for line in report["managed_markdown_actions"]
    )
    assert report["settings_permissions_actions"]


def test_refresh_is_idempotent(repo) -> None:
    apply_bundle(repo, _bundle(), source="test")
    first_permissions = _manifest(repo)["settings_permissions"]
    report = apply_bundle(repo, _bundle(), operation="refresh", source="test")
    assert report["managed_markdown_written"] == []
    assert _manifest(repo)["settings_permissions"] == first_permissions


def test_refresh_retires_permission_yoke_stopped_rendering(repo) -> None:
    apply_bundle(repo, _bundle(), source="test")
    settings = _settings(repo)
    settings["permissions"]["allow"].append("OperatorTool")
    (repo / _LOCAL).write_text(json.dumps(settings), encoding="utf-8")
    bundle = _bundle()
    bundle["claude_settings_permissions"]["allow"].remove("Write(**)")

    apply_bundle(repo, bundle, operation="refresh", source="test")

    allow = _settings(repo)["permissions"]["allow"]
    assert "Write(**)" not in allow
    assert "OperatorTool" in allow
    rendered = _manifest(repo)["settings_permissions"]["rendered_allow"]
    assert "Write(**)" not in rendered


def test_preexisting_file_preserved_and_uninstall(repo) -> None:
    (repo / "AGENTS.md").write_text("# Platform rules\n\nkeep me\n", encoding="utf-8")
    apply_bundle(repo, _bundle(), source="test")

    agents = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "keep me" in agents  # project content preserved
    assert MANAGED_BLOCK_BEGIN in agents  # block inserted
    assert _manifest(repo)["managed_markdown"]["AGENTS.md"]["file_created"] is False

    project_install.uninstall(repo)
    # AGENTS.md pre-existed -> kept, block stripped, project content intact
    assert (repo / "AGENTS.md").exists()
    after = (repo / "AGENTS.md").read_text(encoding="utf-8")
    assert "keep me" in after
    assert MANAGED_BLOCK_BEGIN not in after
    # Redundant instruction shells are never created
    assert not (repo / "CLAUDE.md").exists()
    assert not (repo / "CODEX.md").exists()


def test_refresh_overwrites_edited_block(repo) -> None:
    apply_bundle(repo, _bundle(), source="test")
    agents_path = repo / "AGENTS.md"
    tampered = agents_path.read_text(encoding="utf-8").replace(
        "Worktree discipline etc.", "I DELETED THE RULES"
    )
    agents_path.write_text(tampered, encoding="utf-8")

    apply_bundle(repo, _bundle(), operation="refresh", source="test")
    restored = agents_path.read_text(encoding="utf-8")
    assert "Worktree discipline etc." in restored
    assert "I DELETED THE RULES" not in restored
