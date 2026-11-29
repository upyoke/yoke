"""Tests for manifest-driven linked-lane hook enablement."""

from __future__ import annotations

import json
from pathlib import Path
from yoke_contracts.hook_shell_command import hook_command_source
from yoke_contracts.harness_machine_hooks import entry_commands

from yoke_core.domain.agents_render_claude import render_claude_settings_json
from yoke_core.domain.agents_render_codex import render_codex_hooks_json
from yoke_core.domain.agents_render_cursor import render_cursor_hooks_json
from yoke_core.domain.worktree_harness_enablement import (
    load_hook_enablement_contributions,
    prepare_worktree_harnesses,
)


def test_all_harness_manifests_declare_lane_enablement() -> None:
    contributions = load_hook_enablement_contributions()
    by_harness = {item.harness_id: item for item in contributions}

    assert set(by_harness) == {"claude-code", "codex", "cursor"}
    assert by_harness["claude-code"].config_path == ".claude/settings.json"
    assert by_harness["cursor"].config_path == ".cursor/hooks.json"
    for contribution in contributions:
        assert contribution.root_env_var == "YOKE_ROOT"
        assert "verify_environment_export" in contribution.operations


def test_rendered_hook_commands_export_the_lane_root() -> None:
    for rendered in (
        render_claude_settings_json(),
        render_codex_hooks_json(),
        render_cursor_hooks_json(),
    ):
        commands = [
            hook_command_source(command)
            for entries in json.loads(rendered)["hooks"].values()
            for entry in entries
            for command in entry_commands(entry)
        ]
        assert commands and all("YOKE_ROOT=" in command for command in commands)


def test_lane_preparation_runs_declared_operations(tmp_path: Path, monkeypatch) -> None:
    adapter_root = tmp_path / "adapter"
    source = tmp_path / "checkout"
    target = source / ".worktrees" / "lane"
    for harness_id, config_path, operations in (
        (
            "claude-code",
            ".claude/settings.json",
            ["verify_hook_config", "verify_environment_export"],
        ),
        (
            "codex",
            ".codex/hooks.json",
            ["verify_hook_config", "verify_environment_export"],
        ),
        (
            "cursor",
            ".cursor/hooks.json",
            ["verify_hook_config", "verify_environment_export"],
        ),
    ):
        manifest_dir = adapter_root / "runtime" / "harness" / harness_id
        manifest_dir.mkdir(parents=True, exist_ok=True)
        (manifest_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "harness_id": harness_id,
                    "supports": {"optional_local_affordances": ["session_start_hook"]},
                    "worktree_hook_enablement": {
                        "config_path": config_path,
                        "operations": operations,
                        "environment": {
                            "root_variable": "YOKE_ROOT",
                            "root_expression": "${PWD}",
                        },
                    },
                }
            ),
            encoding="utf-8",
        )
        for root in (source, target):
            config_file = root / config_path
            config_file.parent.mkdir(parents=True, exist_ok=True)
            config_file.write_text(
                '{"hooks":{},"command":"env YOKE_ROOT=\\"${PWD}\\" yoke"}',
                encoding="utf-8",
            )

    reports = prepare_worktree_harnesses(
        str(source),
        str(target),
        adapter_root=str(adapter_root),
    )
    report_map = {report.harness_id: report for report in reports}

    assert set(report_map) == {"claude-code", "codex", "cursor"}
    assert report_map["claude-code"].actions == [
        "verified hook config",
        "verified YOKE_ROOT lane export",
    ]
    assert "verified YOKE_ROOT lane export" in report_map["codex"].actions
    assert report_map["cursor"].warnings == []


def _claude_manifest(adapter_root: Path, platforms: list[str]) -> None:
    manifest_dir = adapter_root / "runtime" / "harness" / "claude"
    manifest_dir.mkdir(parents=True)
    (manifest_dir / "manifest.json").write_text(json.dumps({
        "harness_id": "claude-code",
        "worktree_hook_enablement": {
            "config_path": ".claude/settings.json",
            "operations": ["verify_hook_config"],
            "environment": {"root_variable": "YOKE_ROOT", "root_expression": "${PWD}"},
            "lane_local_settings": {
                "path": ".claude/settings.local.json", "platforms": platforms,
            },
        },
    }), encoding="utf-8")


def test_shipped_claude_manifest_declares_the_windows_lane_copy() -> None:
    manifest = json.loads(
        (Path(__file__).resolve().parents[2] / "runtime/harness/claude/manifest.json")
        .read_text(encoding="utf-8")
    )
    assert manifest["worktree_hook_enablement"]["lane_local_settings"] == {
        "path": ".claude/settings.local.json", "platforms": ["win32"],
    }


def test_lane_gets_the_checkouts_local_settings_without_project_hooks(
    tmp_path: Path, monkeypatch
) -> None:
    import sys

    adapter_root, source = tmp_path / "adapter", tmp_path / "checkout"
    target = source / ".worktrees" / "lane"
    target.mkdir(parents=True)
    _claude_manifest(adapter_root, [sys.platform])
    local = source / ".claude/settings.local.json"
    local.parent.mkdir(parents=True)
    local.write_text('{"permissions": {"allow": ["Bash"]}}', encoding="utf-8")

    [report] = prepare_worktree_harnesses(str(source), str(target), adapter_root=str(adapter_root))

    assert report.actions == ["copied .claude/settings.local.json from the checkout"]
    assert report.warnings == []  # no project hook file is not a lane problem
    copied = target / ".claude/settings.local.json"
    assert copied.read_text(encoding="utf-8") == local.read_text(encoding="utf-8")
    copied.write_text("{}", encoding="utf-8")
    assert prepare_worktree_harnesses(str(source), str(target), adapter_root=str(adapter_root)) == ()
    assert copied.read_text(encoding="utf-8") == "{}"  # the lane's own copy is kept


def test_other_platforms_read_the_checkout_settings_in_place(tmp_path: Path) -> None:
    adapter_root, source = tmp_path / "adapter", tmp_path / "checkout"
    target = source / ".worktrees" / "lane"
    target.mkdir(parents=True)
    _claude_manifest(adapter_root, ["no-such-platform"])
    (source / ".claude").mkdir()
    (source / ".claude/settings.local.json").write_text("{}", encoding="utf-8")
    assert prepare_worktree_harnesses(str(source), str(target), adapter_root=str(adapter_root)) == ()
    assert not (target / ".claude/settings.local.json").exists()


def test_an_installed_yoke_finds_the_packaged_manifests(tmp_path: Path, monkeypatch) -> None:
    """A wheel install keeps runtime/harness inside its packaged bundle tree."""
    import sys

    from yoke_core.domain import install_bundle, worktree_harness_enablement

    packaged = tmp_path / "site-packages" / "yoke_core" / "install_bundle_tree"
    _claude_manifest(packaged, [sys.platform])
    monkeypatch.delenv("YOKE_SERVER_TREE_ROOT", raising=False)
    monkeypatch.setattr(install_bundle, "source_checkout_root", lambda _file: None)
    monkeypatch.setattr(install_bundle, "packaged_tree_root", lambda: packaged)
    source, target = tmp_path / "checkout", tmp_path / "lane"
    (source / ".claude").mkdir(parents=True)
    (source / ".claude" / "settings.local.json").write_text('{"permissions": {}}\n')
    target.mkdir()

    [report] = worktree_harness_enablement.prepare_worktree_harnesses(str(source), str(target))

    assert report.harness_id == "claude-code"
    assert (target / ".claude" / "settings.local.json").read_text() == '{"permissions": {}}\n'


def test_missing_manifests_fail_loudly(tmp_path: Path) -> None:
    import pytest

    with pytest.raises(FileNotFoundError, match="harness manifests are missing"):
        prepare_worktree_harnesses(str(tmp_path), str(tmp_path), adapter_root=str(tmp_path))
