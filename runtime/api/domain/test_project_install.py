"""Tests for ``yoke project install`` record and bundle-shape behavior.

Drives :func:`project_install.apply_bundle` (the network-free core) with a
fake bundle dict against a tmp repo; the seed-if-missing contract pass
lives in ``test_project_install_contract.py``.
"""

from __future__ import annotations

import json

import pytest

from yoke_cli.project_install.runner import ProjectInstallError, apply_bundle
from yoke_core.domain.project_install_test_helpers import make_bundle
from yoke_contracts.project_contract.install_manifest import install_manifest_path
from runtime.api.domain.project_install_test_support import (
    _tree_bytes,
    git_checkout,
    record_path,
)


@pytest.fixture()
def repo(tmp_path):
    return git_checkout(tmp_path / "repo")


def _manifest(repo) -> dict:
    return json.loads(install_manifest_path(repo).read_text(encoding="utf-8"))


def test_fresh_install_writes_the_record_and_no_layer(repo) -> None:
    report = apply_bundle(repo, make_bundle(), source="test")

    manifest = _manifest(repo)
    assert manifest["manifest_schema"] == 1
    assert manifest["yoke_version"] == "9.9.9"
    assert manifest["project_id"] == 7
    for retired in ("files", "hook_entries", "managed_markdown", "skill_discovery_links"):
        assert retired not in manifest
    for absent in (".agents", ".claude/agents", ".claude/rules", ".codex", "AGENTS.md"):
        assert not (repo / absent).exists()
    assert not (repo / ".claude/settings.json").exists()
    assert report["machine_config_newly_registered"] is False


def test_keys_an_older_server_sends_are_ignored(repo) -> None:
    bundle = make_bundle()
    bundle["files"] = [{"path": ".agents/skills/yoke/SKILL.md", "content": "x\n"}]
    bundle["hooks"] = {"claude_settings_hooks": {"Stop": []}}
    bundle["managed_markdown"] = {"blocks": {}, "targets": [{"path": "AGENTS.md"}]}
    bundle["skill_discovery_links"] = {".claude/skills/yoke": "../../.agents/skills/yoke"}

    apply_bundle(repo, bundle, source="test")

    assert not (repo / ".agents").exists()
    assert not (repo / ".claude/skills").exists()
    assert not (repo / ".claude/settings.json").exists()
    assert not (repo / "AGENTS.md").exists()


def test_second_run_is_a_no_op(repo) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    before = _manifest(repo)

    report = apply_bundle(repo, make_bundle(), source="test")

    assert report["contract_files_written"] == []
    assert report["warnings"] == []
    assert _manifest(repo) == before


def test_unsupported_bundle_schema_is_refused(repo) -> None:
    with pytest.raises(ProjectInstallError) as exc_info:
        apply_bundle(repo, make_bundle(bundle_schema=999), source="test")
    assert "rerun the public installer" in str(exc_info.value)


def test_unsupported_manifest_schema_is_refused(repo) -> None:
    record_path(repo).write_text(
        json.dumps({"manifest_schema": 99}), encoding="utf-8"
    )

    with pytest.raises(ProjectInstallError):
        apply_bundle(repo, make_bundle(), source="test")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("contract_files", ".yoke/policy"),
        ("strategy_files", [".yoke/strategy/MISSION.md"]),
        ("clone_excludes", ["*.py"]),
    ],
)
def test_malformed_prior_manifest_shape_fails_before_mutation(
    repo,
    field,
    value,
) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    manifest = _manifest(repo)
    manifest[field] = value
    record_path(repo).write_text(json.dumps(manifest), encoding="utf-8")
    before = _tree_bytes(repo)

    with pytest.raises(ProjectInstallError):
        apply_bundle(repo, make_bundle(), source="test")

    assert _tree_bytes(repo) == before


def test_symlink_parent_escape_fails_before_any_mutation(repo, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / ".yoke").symlink_to(outside, target_is_directory=True)
    before = _tree_bytes(repo)

    with pytest.raises(ProjectInstallError, match="resolves outside repo root"):
        apply_bundle(repo, make_bundle(), source="test")

    assert _tree_bytes(repo) == before
    assert list(outside.iterdir()) == []
