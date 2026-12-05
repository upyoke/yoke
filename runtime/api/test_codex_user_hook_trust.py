"""Codex trust for the user-level hooks file covers only Yoke's handlers."""

from __future__ import annotations

import json
import os
from pathlib import Path

from yoke_contracts.codex_hook_trust_toml import read_trust_state, entries_for
from yoke_contracts.codex_user_hook_trust import trusted_handler_suffixes
from yoke_harness.hooks.machine_hooks import ensure_machine_hooks, remove_machine_hooks


def _codex(tmp_path: Path) -> tuple[dict[str, str], Path, Path]:
    home = tmp_path / ".codex"
    home.mkdir()
    return {"HOME": str(tmp_path)}, home / "hooks.json", home / "config.toml"


def _trusted(config: Path, hooks: Path) -> dict[str, str]:
    state, _ = read_trust_state(config)
    return entries_for(state, hooks)


def _all_current(hooks: Path, config: Path) -> bool:
    """True when every handler in the file carries its current trusted hash."""
    handlers = sum(
        len(group["hooks"])
        for groups in json.loads(hooks.read_text())["hooks"].values()
        for group in groups
    )
    return len(trusted_handler_suffixes(hooks, config)) == handlers > 0


def test_install_trusts_yoke_handlers_and_reinstall_is_a_noop(tmp_path):
    env, hooks, config = _codex(tmp_path)
    [result] = ensure_machine_hooks(["codex"], env)
    assert result.outcome == "installed", result.line()
    assert _all_current(hooks, config)
    text = config.read_text()

    ensure_machine_hooks(["codex"], env)
    assert config.read_text() == text


def test_a_persons_untrusted_handler_stays_untrusted(tmp_path):
    env, hooks, config = _codex(tmp_path)
    mine = {"hooks": [{"type": "command", "command": "echo mine"}]}
    hooks.write_text(json.dumps({"hooks": {"Stop": [mine]}}))

    ensure_machine_hooks(["codex"], env)
    trusted = _trusted(config, hooks)
    assert "stop:0:0" not in trusted  # the person's own handler
    assert "stop:1:0" in trusted  # Yoke's handler, appended after it


def test_changed_file_is_retrusted(tmp_path):
    env, hooks, config = _codex(tmp_path)
    ensure_machine_hooks(["codex"], env)
    document = json.loads(hooks.read_text())
    handler = document["hooks"]["Stop"][0]["hooks"][0]
    handler["commandWindows" if os.name == "nt" else "command"] += " --stale"
    hooks.write_text(json.dumps(document))
    assert not _all_current(hooks, config)

    ensure_machine_hooks(["codex"], env)
    assert _all_current(hooks, config)


def test_uninstall_removes_yoke_trust_and_keeps_unrelated_config(tmp_path):
    env, hooks, config = _codex(tmp_path)
    config.write_text('model = "o5"\n')
    ensure_machine_hooks(["codex"], env)
    assert _trusted(config, hooks)

    results = {r.harness_id: r for r in remove_machine_hooks(env)}
    assert results["codex"].outcome == "deleted"
    assert _trusted(config, hooks) == {}
    assert 'model = "o5"' in config.read_text()


def test_codex_absent_writes_no_trust(tmp_path):
    [result] = ensure_machine_hooks(["codex"], {"HOME": str(tmp_path)})
    assert result.outcome == "codex_not_installed"
    assert not (tmp_path / ".codex").exists()


def test_symlinked_codex_home_keys_trust_by_the_resolved_path(tmp_path):
    real = tmp_path / "real-codex"
    real.mkdir()
    (tmp_path / "link").mkdir()
    linked = tmp_path / "link" / "codex"
    linked.symlink_to(real)
    env = {"HOME": str(tmp_path), "CODEX_HOME": str(linked)}

    ensure_machine_hooks(["codex"], env)
    config = real / "config.toml"
    assert _trusted(config, real.resolve() / "hooks.json")
    assert _trusted(config, linked / "hooks.json") == {}
