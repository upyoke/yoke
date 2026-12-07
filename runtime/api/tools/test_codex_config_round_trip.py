"""Yoke's Codex config edits undo byte for byte, so repeated cycles never grow it."""

from __future__ import annotations

from yoke_contracts.testing.real_home_isolation import set_home

import io
from pathlib import Path

import pytest

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.codex_hook_trust_toml import append_hook_entries, filter_tables
from yoke_contracts.harness_posture_install import configure_harness_unattended_posture
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_contracts.harness_unattended_posture import codex_config_path, cursor_config_path

OPERATOR_CONFIGS = {
    "table-after-blank": 'model = "o3"\n\n[tui]\nnotifications = true\n',
    "keys-only": 'model = "o3"\n',
    "table-only": "[tui]\nnotifications = true\n",
    "crlf": 'model = "o3"\r\n\r\n[tui]\r\nnotifications = true\r\n',
    "crlf-keys-only": 'model = "o3"\r\n',
    "no-final-newline": 'model = "o3"',
    "table-no-final-newline": 'model = "o3"\n\n[tui]\nnotifications = true',
    "crlf-no-final-newline": 'model = "o3"\r\n\r\n[tui]\r\nnotifications = true',
}


@pytest.mark.parametrize("text", OPERATOR_CONFIGS.values(), ids=OPERATOR_CONFIGS.keys())
def test_removing_appended_hook_tables_restores_the_config(text):
    hooks = Path("/home/person/.codex/hooks.json")
    appended = append_hook_entries(text, hooks, {"pre_tool_use:0:0": "sha256:abc", "stop:0:0": "sha256:def"})
    keys = {f"{hooks}:pre_tool_use:0:0", f"{hooks}:stop:0:0"}
    filtered, removed, _ = filter_tables(appended, keys, set())
    assert removed == 2
    assert filtered == text
    again = append_hook_entries(filtered, hooks, {"pre_tool_use:0:0": "sha256:abc"})
    assert filter_tables(again, keys, set())[0] == text


@pytest.mark.parametrize("text", OPERATOR_CONFIGS.values(), ids=OPERATOR_CONFIGS.keys())
def test_posture_setup_then_uninstall_leaves_the_config_unchanged(tmp_path, monkeypatch, text):
    set_home(monkeypatch, str(tmp_path))
    monkeypatch.setenv("YOKE_HOME", str(tmp_path / ".yoke"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    assert ledger.ledger_path().resolve().is_relative_to(tmp_path.resolve())
    path = codex_config_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(text.encode("utf-8"))  # exact bytes; text mode would translate line endings
    for _cycle in range(2):
        configure_harness_unattended_posture(harnesses=("codex",), stream=io.StringIO())
        assert 'approval_policy = "never"' in path.read_bytes().decode("utf-8")
        revert_recorded()
        assert path.read_bytes() == text.encode("utf-8")


def test_yoke_created_cursor_config_is_removed_by_uninstall(tmp_path, monkeypatch):
    set_home(monkeypatch, str(tmp_path))
    monkeypatch.setenv("YOKE_HOME", str(tmp_path / ".yoke"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    assert ledger.ledger_path().resolve().is_relative_to(tmp_path.resolve())
    path = cursor_config_path()
    path.parent.mkdir(parents=True)
    configure_harness_unattended_posture(harnesses=("cursor",), stream=io.StringIO())
    assert '"unrestricted"' in path.read_text(encoding="utf-8")
    revert_recorded()
    assert not path.exists()
    assert path.parent.is_dir()


def test_removing_adjacent_trailing_tables_keeps_the_final_newline():
    """Tables written with no blank line between them are not Yoke's appends."""
    kept = '[projects."/work/main"]\ntrust_level = "trusted"\n'
    text = kept + '[projects."/work/lane"]\ntrust_level = "trusted"\n'
    filtered, _, removed = filter_tables(text, set(), {"/work/lane"})
    assert removed == 1
    assert filtered == kept
