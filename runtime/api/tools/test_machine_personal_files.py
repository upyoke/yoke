"""Personal rules-pointer files and the Cursor allowance, written with machine hooks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts import harness_settings_revert
from yoke_contracts.harness_install_path import is_recorded
from yoke_contracts.agent_rules_pointer import (
    CLAUDE_PERSONAL_RULES_FILE,
    claude_personal_rules_text,
    shipped_rules_path,
)
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_harness.hooks import machine_personal_files
from yoke_harness.hooks.machine_hooks import ensure_harness
from yoke_harness.hooks.machine_hooks_inspect import inspect_machine_hooks
from yoke_harness.hooks.machine_personal_files import (
    CURSOR_TERMINAL_ALLOW_ENTRY,
    RULES_MISSING,
    ensure_personal_files,
)

CLAUDE = HARNESS_MACHINE_HOOKS["claude-code"]
CURSOR = HARNESS_MACHINE_HOOKS["cursor"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "yoke-home"))
    for home in (".claude", ".cursor", ".codex"):
        (tmp_path / home).mkdir()
    return {"HOME": str(tmp_path)}


def _rules_file(tmp_path: Path) -> Path:
    return tmp_path / ".claude" / CLAUDE_PERSONAL_RULES_FILE


def test_shipped_rules_path_is_the_public_rules_doc():
    path = shipped_rules_path()
    assert path is not None and path.is_file()
    assert path.as_posix().endswith("docs/public/agents/rules.md")


def test_claude_rules_file_is_written_once_and_removed_by_uninstall(tmp_path, env):
    assert ensure_harness(CLAUDE, env).outcome == "installed"
    target = _rules_file(tmp_path)
    assert target.read_text(encoding="utf-8") == claude_personal_rules_text(
        shipped_rules_path()
    )
    assert ensure_personal_files(CLAUDE, env) == []
    assert ensure_personal_files(CLAUDE, env, apply=False) == []
    assert is_recorded(ledger.created_file_entry(target))
    harness_settings_revert.revert_recorded()
    assert not target.exists() and not target.parent.exists()


def test_claude_rules_file_follows_a_moved_install(tmp_path, env, monkeypatch):
    ensure_personal_files(CLAUDE, env)
    moved = tmp_path / "release" / "rules.md"
    monkeypatch.setattr(machine_personal_files, "shipped_rules_path", lambda: moved)
    assert "stale" in ensure_personal_files(CLAUDE, env, apply=False)[0]
    assert ensure_personal_files(CLAUDE, env) == []
    assert str(moved) in _rules_file(tmp_path).read_text(encoding="utf-8")


def test_claude_rules_file_never_overwrites_a_persons_file(tmp_path, env):
    target = _rules_file(tmp_path)
    target.parent.mkdir()
    target.write_text("mine\n", encoding="utf-8")
    [line] = ensure_personal_files(CLAUDE, env)
    assert "Yoke did not write it" in line and "move that file aside" in line
    assert target.read_text(encoding="utf-8") == "mine\n"
    assert [r for r in inspect_machine_hooks(env) if r.harness_id == "claude-code"]


def test_missing_rules_file_is_named(env, monkeypatch):
    monkeypatch.setattr(machine_personal_files, "shipped_rules_path", lambda: None)
    assert ensure_personal_files(CLAUDE, env) == [RULES_MISSING]


def test_cursor_never_creates_a_file_owned_list(tmp_path, env):
    (tmp_path / ".cursor" / "sandbox.json").write_text('{"type": "workspace"}')
    assert ensure_personal_files(CURSOR, env) == []
    assert not (tmp_path / ".cursor" / "permissions.json").exists()
    assert json.loads((tmp_path / ".cursor" / "sandbox.json").read_text()) == {
        "type": "workspace"
    }


def test_cursor_adds_to_kept_lists_and_preserves_entries(tmp_path, env, monkeypatch):
    sandbox = tmp_path / ".cursor" / "sandbox.json"
    permissions = tmp_path / ".cursor" / "permissions.json"
    sandbox.write_text(json.dumps({"readBoundary": "workspace", "additionalReadPaths": ["~/notes"]}))
    permissions.write_text(json.dumps({"terminalAllowlist": ["git"], "autoRun": {}}))
    assert ensure_personal_files(CURSOR, env, apply=False)
    assert ensure_personal_files(CURSOR, env) == []
    rules = str(shipped_rules_path())
    assert json.loads(sandbox.read_text())["additionalReadPaths"] == ["~/notes", rules]
    assert json.loads(permissions.read_text()) == {
        "terminalAllowlist": ["git", CURSOR_TERMINAL_ALLOW_ENTRY],
        "autoRun": {},
    }
    moved = tmp_path / "release" / "rules.md"
    monkeypatch.setattr(machine_personal_files, "shipped_rules_path", lambda: moved)
    assert ensure_personal_files(CURSOR, env) == []
    assert json.loads(sandbox.read_text())["additionalReadPaths"] == ["~/notes", str(moved)]
    harness_settings_revert.revert_recorded()
    assert json.loads(sandbox.read_text())["additionalReadPaths"] == ["~/notes"]
    assert json.loads(permissions.read_text())["terminalAllowlist"] == ["git"]


def test_cursor_unreadable_list_file_names_the_manual_step(tmp_path, env):
    (tmp_path / ".cursor" / "permissions.json").write_text("// jsonc\n{}")
    [line] = ensure_personal_files(CURSOR, env)
    assert "terminalAllowlist" in line and repr(CURSOR_TERMINAL_ALLOW_ENTRY) in line


def test_codex_has_no_personal_rules_file(tmp_path, env):
    assert ensure_personal_files(HARNESS_MACHINE_HOOKS["codex"], env) == []
    assert sorted(p.name for p in (tmp_path / ".codex").iterdir()) == []


@pytest.mark.posix_only(reason="POSIX file modes; Windows keeps the owner-only access list instead")
def test_cursor_list_edit_keeps_an_owner_only_file_owner_only(tmp_path, env):
    import os
    import stat

    permissions = tmp_path / ".cursor" / "permissions.json"
    permissions.write_text(json.dumps({"terminalAllowlist": ["git"]}))
    permissions.chmod(0o600)
    previous = os.umask(0o022)
    try:
        assert ensure_personal_files(CURSOR, env) == []
        assert stat.S_IMODE(permissions.stat().st_mode) == 0o600
        harness_settings_revert.revert_recorded()
        assert stat.S_IMODE(permissions.stat().st_mode) == 0o600
        assert json.loads(permissions.read_text())["terminalAllowlist"] == ["git"]
    finally:
        os.umask(previous)
