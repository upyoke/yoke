"""Posture and hook settings are checked, written and recorded under one lock.

A setting Yoke writes without a record is one ``yoke uninstall`` cannot
revert, so a busy record lock must refuse the write, a failed record must
fail Setup's row, and a later fix must record a value it finds already set.
"""

from __future__ import annotations

from yoke_contracts.testing.real_home_isolation import set_home

import io
import json
from pathlib import Path

import pytest
from filelock import FileLock

from yoke_contracts import codex_hook_trust_toml, filesystem_safety
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_posture_install import configure_harness_unattended_posture
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_contracts.harness_unattended_posture import (
    claude_settings_path,
    codex_config_path,
    cursor_config_path,
)
from yoke_harness import harness_setup_reconcile as reconcile

PROMPTING = {
    "claude-code": json.dumps({"permissions": {"defaultMode": "auto"}}),
    "cursor": json.dumps({"approvalMode": "allowlist", "sandbox": {"mode": "enabled"}}),
    "codex": 'approval_policy = "on-request"\nsandbox_mode = "workspace-write"\n',
}
UNATTENDED = {
    "claude-code": json.dumps({"permissions": {"defaultMode": "bypassPermissions"}}),
    "cursor": json.dumps({"approvalMode": "unrestricted", "sandbox": {"mode": "disabled"}}),
    "codex": 'approval_policy = "never"\nsandbox_mode = "danger-full-access"\n',
}
PATHS = {"claude-code": claude_settings_path, "cursor": cursor_config_path, "codex": codex_config_path}


@pytest.fixture
def home(tmp_path: Path, monkeypatch):
    set_home(monkeypatch, str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("YOKE_HOME", str(tmp_path / ".yoke"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    assert ledger.ledger_path().resolve().is_relative_to(tmp_path.resolve())
    return tmp_path


def _seed(harness: str, text: str) -> Path:
    path = PATHS[harness]()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _posture_row(harness: str) -> reconcile.HarnessSetupRow:
    """Setup's and the doctor fix's real reconcile, outside any checkout."""
    rows = reconcile.reconcile_harness_setup(paths=[]).rows
    return next(row for row in rows if row.harness_id == harness and row.facet == "posture")


@pytest.mark.parametrize("harness", ["claude-code", "cursor", "codex"])
def test_busy_record_lock_refuses_a_posture_write(home, harness):
    path = _seed(harness, PROMPTING[harness])
    with ledger.mutation():
        reported = configure_harness_unattended_posture(harnesses=(harness,), stream=io.StringIO())
    assert path.read_text(encoding="utf-8") == PROMPTING[harness]
    assert any(ledger.INSTALL_FAILED in line and "record lock busy" in line for line in reported)
    assert any(ledger.RETRY_INSTALL in line for line in reported)
    assert ledger.read() == []


@pytest.mark.parametrize("seed", [PROMPTING, UNATTENDED], ids=["prompting", "set-unrecorded"])
@pytest.mark.parametrize("harness", ["claude-code", "cursor", "codex"])
def test_busy_record_lock_refuses_the_setup_row(home, harness, seed):
    path = _seed(harness, seed[harness])
    with ledger.mutation():
        row = _posture_row(harness)
    assert row.outcome == "refused"
    assert ledger.INSTALL_FAILED in row.detail and "record lock busy" in row.detail
    assert path.read_text(encoding="utf-8") == seed[harness]
    assert ledger.read() == []


def test_write_that_fails_before_changing_anything_says_so(home, tmp_path):
    def fail():
        raise PermissionError("simulated write failure")

    [line] = ledger.recorded_write("codex", tmp_path / "config.toml", fail)
    assert ledger.INSTALL_FAILED in line and "could not be updated" in line
    assert "was changed" not in line
    assert ledger.read() == []


@pytest.mark.parametrize("harness", ["claude-code", "cursor", "codex"])
def test_failed_record_fails_the_setup_row(home, harness, monkeypatch):
    _seed(harness, PROMPTING[harness])
    replace = ledger.os.replace

    def refuse_ledger(source, target):
        if Path(target) == ledger.ledger_path():
            raise PermissionError("simulated save failure")
        return replace(source, target)

    monkeypatch.setattr(ledger.os, "replace", refuse_ledger)
    monkeypatch.setattr(filesystem_safety, "_RETRY_SHARING_VIOLATIONS", False)
    row = _posture_row(harness)
    assert row.outcome == "failed"
    assert ledger.SAVE_FAILED in row.detail and "not recorded" in row.detail


@pytest.mark.parametrize("harness", ["claude-code", "cursor", "codex"])
def test_fix_records_an_unattended_value_set_without_a_record(home, harness):
    path = _seed(harness, UNATTENDED[harness])
    assert ledger.read() == []
    row = _posture_row(harness)
    assert row.outcome == "written"
    assert any(entry["file"] == str(path) for entry in ledger.read())
    again = _posture_row(harness)
    assert again.outcome == "already_set"
    revert_recorded()
    assert "bypassPermissions" not in path.read_text(encoding="utf-8")
    assert "danger-full-access" not in path.read_text(encoding="utf-8")
    assert "unrestricted" not in path.read_text(encoding="utf-8")


class _KeepsSidecar(FileLock):
    """A FileLock whose release keeps its sidecar, as filelock 3.32 does."""

    def release(self, force: bool = False) -> None:
        kept = Path(self.lock_file).exists()
        super().release(force=force)
        if kept:
            Path(self.lock_file).touch()


def test_uninstall_leaves_no_codex_lock_sidecar(home, monkeypatch):
    path = _seed("codex", PROMPTING["codex"])
    monkeypatch.setattr(codex_hook_trust_toml, "FileLock", _KeepsSidecar)
    configure_harness_unattended_posture(harnesses=("codex",), stream=io.StringIO())
    sidecar = path.with_name(f".{path.name}.yoke.lock")
    assert not sidecar.exists()
    revert_recorded()
    assert path.read_text(encoding="utf-8") == PROMPTING["codex"]
    assert not sidecar.exists()


@pytest.mark.parametrize("windows", [
    pytest.param(True, id="windows"),
    pytest.param(False, id="posix", marks=pytest.mark.posix_only(
        reason="POSIX can unlink an open sidecar; Windows revert cannot")),
])
def test_sidecar_that_cannot_be_unlinked_while_held(home, monkeypatch, windows):
    """Windows retries after release; POSIX never unlinks an unlocked sidecar."""
    path = _seed("codex", PROMPTING["codex"])
    unlink, calls = codex_hook_trust_toml._unlink, []

    def refused_while_held(lock_path):
        calls.append(lock_path)
        return False if len(calls) == 1 else unlink(lock_path)

    monkeypatch.setattr(codex_hook_trust_toml, "_unlink", refused_while_held)
    monkeypatch.setattr(codex_hook_trust_toml, "_UNLINK_AFTER_RELEASE", windows)
    monkeypatch.setattr(codex_hook_trust_toml, "FileLock", _KeepsSidecar)
    configure_harness_unattended_posture(harnesses=("codex",), stream=io.StringIO())
    sidecar = path.with_name(f".{path.name}.yoke.lock")
    recorded = any(entry["kind"] == "created_file" and entry["file"] == str(sidecar) for entry in ledger.read())
    if windows:
        assert len(calls) == 2 and not sidecar.exists() and not recorded
    else:
        assert len(calls) == 1 and sidecar.exists() and recorded
        revert_recorded()
        assert not sidecar.exists()


def test_busy_codex_config_lock_refuses_the_row_for_a_set_value(home, monkeypatch):
    path = _seed("codex", UNATTENDED["codex"])
    monkeypatch.setattr(codex_hook_trust_toml, "CONFIG_LOCK_TIMEOUT_SECONDS", 0.05)
    sidecar = path.with_name(f".{path.name}.yoke.lock")
    with FileLock(str(sidecar)):
        row = _posture_row("codex")
    assert row.outcome in ("refused", "failed")
    assert ledger.INSTALL_FAILED in row.detail
    assert path.read_text(encoding="utf-8") == UNATTENDED["codex"]
    assert not any(entry["file"] == str(path) for entry in ledger.read())
