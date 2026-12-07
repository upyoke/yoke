"""A busy install recovers through release update and uninstall."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from runtime.api.tools.test_harness_install_lock import _later_release
from runtime.api.tools.test_harness_install_lock import home as home, install as install
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_install_path import is_recorded
from yoke_contracts import machine_skill_agents_install as agents
from yoke_contracts.agent_rules_pointer import claude_personal_rules_text
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_harness.hooks.machine_personal_files import ensure_personal_files

HOLD_OPEN = """
import sys, time
with open(sys.argv[1], "rb"):
    open(sys.argv[2], "w").close()
    time.sleep(float(sys.argv[3]))
"""


def _install_with_busy_ledger(install, monkeypatch):
    # The retired-agent lock error is tested separately. Only suppress it on
    # this call so the underlying write can be observed.
    with ledger.mutation(), monkeypatch.context() as changes:
        changes.setattr(agents, "_remove_retired", lambda *_: None)
        return install.run()


def test_busy_ledger_leaves_install_path_absent(install, monkeypatch):
    warning = _install_with_busy_ledger(install, monkeypatch)
    assert not install.path.exists(), (install.path, warning)


def _release_content(install, home):
    tree = agents.shipped_tree_root()
    if install.path.name == "yoke":
        return agents.skill_files(tree)["SKILL.md"]
    if install.path.suffix == ".toml":
        return agents.agent_files("codex", tree)[install.path.name].encode()
    return claude_personal_rules_text(home / "updated/rules.md").encode()


@pytest.mark.parametrize("checkpoint", ["release", "uninstall"])
def test_busy_install_can_retry_update_and_uninstall(install, home, monkeypatch, checkpoint):
    busy_warning = _install_with_busy_ledger(install, monkeypatch)
    retry_warning = install.run()
    first_content = install.file.read_bytes()
    _later_release(install, home, monkeypatch)
    expected_content = _release_content(install, home)
    release_warning = install.run()
    updated = install.file.read_bytes() == expected_content
    recorded = is_recorded(install.entry)
    lines, failures = revert_recorded()
    remained = install.path.exists()
    print(json.dumps({
        "target": str(install.path), "busy_warning": busy_warning,
        "retry_warning": retry_warning, "release_warning": release_warning,
        "release_content_matches": updated, "release_path_recorded": recorded,
        "uninstall_output": lines, "uninstall_failures": failures,
        "path_remained_after_uninstall": remained,
    }))

    assert not retry_warning
    assert first_content != expected_content
    if checkpoint == "release":
        assert (release_warning, updated, recorded) == ("", True, True)
    else:
        assert not failures
        assert not remained, install.path


# All entries captured after a real fresh install on clean main. Compare
# full records by path; uninstall processes parent folders separately.
_BASELINE_RECORDS = [
    ('created_dir', '.claude/skills/yoke'),
    ('created_parent_dir', '.claude/skills'),
    ('created_dir', '.agents/skills/yoke'),
    ('created_parent_dir', '.agents/skills'),
    ('created_parent_dir', '.agents'),
    ('created_file', '.claude/agents/yoke-architect.md'),
    ('created_file', '.claude/agents/yoke-boss.md'),
    ('created_file', '.claude/agents/yoke-engineer.md'),
    ('created_file', '.claude/agents/yoke-product-designer.md'),
    ('created_file', '.claude/agents/yoke-product-manager.md'),
    ('created_file', '.claude/agents/yoke-simulator.md'),
    ('created_file', '.claude/agents/yoke-tester.md'),
    ('created_parent_dir', '.claude/agents'),
    ('created_file', '.codex/agents/yoke-architect.toml'),
    ('created_file', '.codex/agents/yoke-boss.toml'),
    ('created_file', '.codex/agents/yoke-engineer.toml'),
    ('created_file', '.codex/agents/yoke-product-designer.toml'),
    ('created_file', '.codex/agents/yoke-product-manager.toml'),
    ('created_file', '.codex/agents/yoke-simulator.toml'),
    ('created_file', '.codex/agents/yoke-tester.toml'),
    ('created_parent_dir', '.codex/agents'),
    ('created_file', '.cursor/agents/yoke-architect.md'),
    ('created_file', '.cursor/agents/yoke-boss.md'),
    ('created_file', '.cursor/agents/yoke-engineer.md'),
    ('created_file', '.cursor/agents/yoke-product-designer.md'),
    ('created_file', '.cursor/agents/yoke-product-manager.md'),
    ('created_file', '.cursor/agents/yoke-simulator.md'),
    ('created_file', '.cursor/agents/yoke-tester.md'),
    ('created_parent_dir', '.cursor/agents'),
    ('created_file', '.claude/rules/yoke.md'),
    ('created_parent_dir', '.claude/rules'),
]


def test_fresh_agent_skill_and_rules_records_match_main(home):
    assert ledger.read() == []
    for spec in HARNESS_MACHINE_HOOKS.values():
        spec.home_path().mkdir(parents=True)
    assert not agents.ensure_skill_and_agents().warning
    assert not ensure_personal_files(HARNESS_MACHINE_HOOKS["claude-code"])
    actual = [
        {"kind": entry["kind"], "file": Path(entry["file"]).relative_to(home).as_posix()}
        for entry in ledger.read()
    ]
    assert all("sha256" in entry for entry in ledger.read() if entry["kind"] != "created_parent_dir")
    expected = [{"kind": kind, "file": path} for kind, path in _BASELINE_RECORDS]
    print(json.dumps({"actual": actual, "expected": expected}))
    assert len(actual) == len(expected) == 31
    assert sorted(actual, key=lambda entry: entry["file"]) == sorted(
        expected, key=lambda entry: entry["file"]
    )


def test_record_file_held_open_by_another_process_is_replaced_once_released(install, tmp_path, monkeypatch):
    """Windows refuses to replace a file another process has open; the save retries."""
    record = ledger.ledger_path()
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("[]\n", encoding="utf-8")
    replace, refused, holders = ledger.os.replace, [], []
    ready = tmp_path / "holder-ready"

    def held_at_first_save(source, target):
        if Path(target) == record and not holders:
            # Another process opens the record just as the install saves it.
            holders.append(subprocess.Popen([sys.executable, "-c", HOLD_OPEN, str(record), str(ready), "1.0"]))
            deadline = time.monotonic() + 20
            while not ready.exists():
                assert holders[0].poll() is None and time.monotonic() < deadline, "the holder never opened the record"
                time.sleep(0.01)
        try:
            return replace(source, target)
        except PermissionError:
            refused.append(target)
            raise

    monkeypatch.setattr(ledger.os, "replace", held_at_first_save)
    try:
        assert install.run() == ""
    finally:
        for holder in holders:
            holder.wait(timeout=20)
    assert holders, "the install never saved its record"
    assert is_recorded(install.entry)
    if os.name == "nt":
        assert refused, "the record was never held open while the install saved it"
