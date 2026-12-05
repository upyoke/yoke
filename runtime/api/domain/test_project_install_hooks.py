"""Tests for hook merge/de-merge and ``yoke project uninstall``."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from yoke_contracts.hook_shell_command import windows_hook_command
from yoke_contracts.owner_private_path import is_owner_private_file, write_owner_private
from yoke_cli.project_install.hook_platform import native_bundle_hooks
from yoke_cli.project_install import runner as project_install
from yoke_cli.project_install.runner import ProjectInstallError, apply_bundle
from yoke_core.domain.project_install_test_helpers import (
    CLAUDE_PRE_CMD,
    DEFAULT_CONTRACT_FILES,
    DEFAULT_FILES,
    entry,
    make_bundle,
)
from yoke_contracts.project_contract.install_manifest import install_manifest_path
from runtime.api.domain.project_install_test_support import git_checkout

SETTINGS_REL = ".claude/settings.json"
FOREIGN = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "echo operator-owned"}],
}


@pytest.fixture()
def repo(tmp_path):
    root = git_checkout(tmp_path / "repo")
    return root


def _native_claude_hooks(bundle=None) -> dict:
    """The Claude subtree install writes on this host (installed projects
    keep their native shell form; decision 15934)."""
    return native_bundle_hooks(bundle or make_bundle())["hooks"][
        "claude_settings_hooks"
    ]


def _settings(repo, rel=SETTINGS_REL) -> dict:
    return json.loads((repo / rel).read_text(encoding="utf-8"))


def _write_settings(repo, payload, rel=SETTINGS_REL) -> None:
    (repo / rel).parent.mkdir(parents=True, exist_ok=True)
    (repo / rel).write_text(json.dumps(payload, indent=2) + "\n", "utf-8")


def _tree_bytes(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_merge_creates_settings_file_with_exact_subtree(repo) -> None:
    bundle = make_bundle()

    apply_bundle(repo, bundle, source="test")

    payload = _settings(repo)
    assert payload == {"hooks": _native_claude_hooks(bundle)}
    raw = (repo / SETTINGS_REL).read_text("utf-8")
    assert raw.endswith("\n") and '  "hooks"' in raw  # pretty-printed


def test_merge_preserves_foreign_entries_and_appends_missing(repo) -> None:
    native = _native_claude_hooks()
    yoke_bash = native["PreToolUse"][0]
    _write_settings(
        repo, {"hooks": {"PreToolUse": [FOREIGN, yoke_bash]}, "other": 1}
    )

    report = apply_bundle(repo, make_bundle(), source="test")

    payload = _settings(repo)
    pre = payload["hooks"]["PreToolUse"]
    assert pre[0] == FOREIGN, "foreign entries keep their position"
    assert pre[1] == yoke_bash, "existing Yoke entry is not duplicated"
    assert native["PreToolUse"][1] in pre, "missing matcher appended"
    assert payload["other"] == 1
    assert payload["hooks"]["Stop"], "missing event key added"
    added = report["hooks_added"][SETTINGS_REL]
    assert {(r["event"], r["matcher"]) for r in added} == {
        ("PreToolUse", "Edit"), ("Stop", None),
    }
    assert SETTINGS_REL not in report["created_settings_files"]


def test_merge_distinguishes_matchers_sharing_one_command(repo) -> None:
    # Every Yoke PreToolUse matcher shares one command; identity must be
    # (matcher, command), not the command string alone.
    _write_settings(
        repo, {"hooks": {"PreToolUse": [entry(CLAUDE_PRE_CMD, "Bash")]}}
    )

    apply_bundle(repo, make_bundle(), source="test")

    matchers = [
        e.get("matcher") for e in _settings(repo)["hooks"]["PreToolUse"]
    ]
    assert matchers == ["Bash", "Edit"]


def test_merge_converges_a_yoke_entry_written_in_the_other_shell_form(repo) -> None:
    # A settings file written on another OS holds the same Yoke entry in the
    # other shell form; install must recognize it, not append a duplicate.
    other_form = (
        CLAUDE_PRE_CMD
        if os.name == "nt"
        else windows_hook_command("claude-code", "PreToolUse", "claude")
    )
    _write_settings(repo, {"hooks": {"PreToolUse": [FOREIGN, entry(other_form, "Bash")]}})

    report = apply_bundle(repo, make_bundle(), source="test")

    native = _native_claude_hooks()
    assert _settings(repo)["hooks"]["PreToolUse"] == [FOREIGN, *native["PreToolUse"]]
    assert report["hooks_removed"][SETTINGS_REL] == [
        {"event": "PreToolUse", "matcher": "Bash", "commands": [other_form]},
    ]
    added = report["hooks_added"][SETTINGS_REL]
    assert {(r["event"], r["matcher"]) for r in added} == {
        ("PreToolUse", "Bash"), ("PreToolUse", "Edit"), ("Stop", None),
    }


def test_invalid_settings_json_fails_loudly(repo) -> None:
    (repo / ".claude").mkdir(parents=True)
    (repo / SETTINGS_REL).write_text("{not json", encoding="utf-8")

    with pytest.raises(ProjectInstallError):
        apply_bundle(repo, make_bundle(), source="test")


def test_refresh_materializes_in_repo_legacy_settings_symlink(repo) -> None:
    canonical = repo / "runtime/harness/claude/settings.json"
    canonical.parent.mkdir(parents=True)
    canonical.write_text(
        json.dumps({"hooks": make_bundle()["hooks"]["claude_settings_hooks"]}),
        encoding="utf-8",
    )
    settings = repo / SETTINGS_REL
    settings.parent.mkdir(parents=True)
    settings.symlink_to("../runtime/harness/claude/settings.json")

    apply_bundle(repo, make_bundle(), operation="refresh", source="test")

    assert settings.is_file()
    assert not settings.is_symlink()
    assert _settings(repo)["hooks"] == _native_claude_hooks()


def test_merge_does_not_follow_predictable_temp_symlink(repo) -> None:
    victim = repo.parent / "outside-settings.json"
    victim.write_text("operator data\n", encoding="utf-8")
    temporary = repo / ".claude/settings.json.tmp"
    temporary.parent.mkdir(parents=True)
    temporary.symlink_to(victim)

    apply_bundle(repo, make_bundle(), source="test")

    assert victim.read_text(encoding="utf-8") == "operator data\n"
    assert temporary.is_symlink()
    assert _settings(repo)["hooks"] == _native_claude_hooks()


def test_merge_keeps_private_settings_private(repo) -> None:
    settings = repo / SETTINGS_REL
    settings.parent.mkdir(parents=True, exist_ok=True)
    write_owner_private(settings, json.dumps({"hooks": {}}, indent=2) + "\n")

    apply_bundle(repo, make_bundle(), source="test")

    assert is_owner_private_file(settings)


def test_merge_refuses_internal_symlinked_settings_parent(repo) -> None:
    real_parent = repo / ".claude-real"
    real_parent.mkdir()
    (repo / ".claude").symlink_to(real_parent.name, target_is_directory=True)

    with pytest.raises(ProjectInstallError, match="symlinked parent"):
        apply_bundle(repo, make_bundle(), source="test")

    assert list(real_parent.iterdir()) == []
    assert not install_manifest_path(repo).exists()


def test_invalid_settings_fails_before_other_bundle_mutation(repo) -> None:
    (repo / ".claude").mkdir(parents=True)
    (repo / SETTINGS_REL).write_text("{not json", encoding="utf-8")
    before = _tree_bytes(repo)

    with pytest.raises(ProjectInstallError):
        apply_bundle(repo, make_bundle(), source="test")

    assert _tree_bytes(repo) == before
    assert not (repo / ".codex").exists()


def test_refresh_replaces_stale_yoke_records_and_preserves_foreign(repo) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    payload = _settings(repo)
    payload["hooks"]["PreToolUse"].insert(0, FOREIGN)
    _write_settings(repo, payload)
    selected = {"PreToolUse": [entry("echo selected", "Bash")]}

    report = apply_bundle(
        repo,
        make_bundle(claude=selected),
        operation="refresh",
        source="test",
    )

    assert _settings(repo)["hooks"] == {
        "PreToolUse": [FOREIGN, entry("echo selected", "Bash")],
    }
    assert {(record["event"], record["matcher"]) for record in (
        report["hooks_removed"][SETTINGS_REL]
    )} == {("PreToolUse", "Bash"), ("PreToolUse", "Edit"), ("Stop", None)}
    manifest = json.loads(
        install_manifest_path(repo).read_text(encoding="utf-8")
    )
    assert manifest["hook_entries"][SETTINGS_REL] == [
        {"event": "PreToolUse", "matcher": "Bash", "commands": ["echo selected"]},
    ]


def test_uninstall_removes_yoke_files_hooks_and_manifest(repo) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    modified = DEFAULT_FILES[0]["path"]
    (repo / modified).write_text("operator edits\n", encoding="utf-8")

    report = project_install.uninstall(repo)

    assert sorted(report["files_removed"]) == sorted(
        e["path"] for e in DEFAULT_FILES[1:]
    )
    assert report["files_skipped_modified"] == [modified]
    assert (repo / modified).read_text("utf-8") == "operator edits\n"
    assert report["manifest_removed"] is True
    assert not (repo / ".yoke").exists(), "empty .yoke dir removed"
    # Created-by-install settings files become {"hooks": {}}-empty -> deleted.
    assert sorted(report["settings_files_deleted"]) == [
        ".claude/settings.json", ".codex/hooks.json",
    ]
    assert not (repo / SETTINGS_REL).exists()
    assert not (repo / ".codex/hooks.json").exists()


def test_uninstall_preserves_preexisting_settings_and_foreign_entries(
    repo,
) -> None:
    _write_settings(repo, {"hooks": {"PreToolUse": [FOREIGN]}})

    apply_bundle(repo, make_bundle(), source="test")
    report = project_install.uninstall(repo)

    assert ".claude/settings.json" not in report["settings_files_deleted"]
    payload = _settings(repo)
    assert payload["hooks"]["PreToolUse"] == [FOREIGN]
    assert "Stop" not in payload["hooks"], "event that held only ours removed"
    removed = report["hooks_removed"][SETTINGS_REL]
    assert {(r["event"], r["matcher"]) for r in removed} == {
        ("PreToolUse", "Bash"), ("PreToolUse", "Edit"), ("Stop", None),
    }


def test_uninstall_keeps_created_settings_file_grown_foreign_entries(
    repo,
) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    payload = _settings(repo)
    payload["hooks"]["PreToolUse"].append(FOREIGN)
    _write_settings(repo, payload)

    report = project_install.uninstall(repo)

    assert ".claude/settings.json" not in report["settings_files_deleted"]
    assert _settings(repo)["hooks"]["PreToolUse"] == [FOREIGN]


def test_uninstall_removes_unchanged_contract_files(repo) -> None:
    apply_bundle(repo, make_bundle(), source="test")

    report = project_install.uninstall(repo)

    assert sorted(report["contract_files_removed"]) == sorted(
        e["path"] for e in DEFAULT_CONTRACT_FILES
    )
    assert report["contract_files_preserved_modified"] == []
    assert report["contract_files_already_absent"] == []
    assert not (repo / ".yoke").exists(), "emptied contract dirs removed"


def test_uninstall_preserves_modified_and_preexisting_contract_files(
    repo,
) -> None:
    preexisting = ".yoke/lint-config"
    (repo / ".yoke").mkdir()
    (repo / preexisting).write_text("project-authored policy\n", "utf-8")
    apply_bundle(repo, make_bundle(), source="test")
    edited = DEFAULT_CONTRACT_FILES[1]["path"]
    (repo / edited).write_text("project tuning\n", encoding="utf-8")
    deleted = DEFAULT_CONTRACT_FILES[2]["path"]
    (repo / deleted).unlink()

    report = project_install.uninstall(repo)

    assert report["contract_files_preserved_modified"] == [edited]
    assert report["contract_files_already_absent"] == [deleted]
    assert sorted(report["contract_files_removed"]) == sorted(
        e["path"] for e in DEFAULT_CONTRACT_FILES
        if e["path"] not in (preexisting, edited, deleted)
    ), "pre-existing files were never recorded, so never removed"
    assert (repo / preexisting).read_text("utf-8") == (
        "project-authored policy\n"
    )
    assert (repo / edited).read_text("utf-8") == "project tuning\n"
    assert any(edited in warning for warning in report["warnings"])
    assert (repo / ".yoke").exists(), "preserved files keep the dir"


def test_uninstall_without_registration_or_manifest_is_a_typed_error(repo) -> None:
    with pytest.raises(ProjectInstallError) as exc_info:
        project_install.uninstall(repo)
    assert "project_uninstall_registration_missing" in str(exc_info.value)


def test_uninstall_preflights_malformed_settings_before_file_removal(repo) -> None:
    apply_bundle(repo, make_bundle(), source="test")
    (repo / SETTINGS_REL).write_text("{not json", encoding="utf-8")
    before = _tree_bytes(repo)

    with pytest.raises(ProjectInstallError):
        project_install.uninstall(repo)

    assert _tree_bytes(repo) == before
