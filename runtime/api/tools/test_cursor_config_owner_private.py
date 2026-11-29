"""Cursor's cli-config.json holds its auth cache: Yoke writes it owner-private.

Feedback 99100 / 99110: the generic atomic writer published inherited
permissions when Windows ACL inspection failed, so the Cursor posture write
and its uninstall revert use the owner-private writer instead. Synthetic auth
values only.
"""

from __future__ import annotations

from yoke_contracts.testing.real_home_isolation import set_home

import io
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from yoke_contracts import owner_private_path
from yoke_contracts.cursor_posture_install import configure_cursor_unattended_posture
from yoke_contracts.harness_posture_install import configure_harness_unattended_posture
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_contracts.harness_unattended_posture import cursor_config_path
from yoke_contracts.owner_private_path import is_owner_private_file

SYNTHETIC = {
    "approvalMode": "allowlist",
    "sandbox": {"mode": "enabled"},
    "authInfo": {"email": "qa@example.invalid", "token": "synthetic"},
}


@pytest.fixture
def cursor(tmp_path: Path, monkeypatch) -> Path:
    set_home(monkeypatch, str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / ".config"))
    monkeypatch.setenv("YOKE_HOME", str(tmp_path / ".yoke"))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    target = cursor_config_path()
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps(SYNTHETIC), encoding="utf-8")
    return target


def test_a_write_that_cannot_be_made_private_is_refused_and_leaves_the_file(
    cursor, monkeypatch
):
    before = cursor.read_bytes()
    monkeypatch.setattr(owner_private_path, "is_owner_private_file", lambda _path: False)
    [line] = configure_cursor_unattended_posture()
    assert "could not be updated" in line and "owner_private_write" in line
    assert cursor.read_bytes() == before
    assert list(cursor.parent.glob(f".{cursor.name}.*")) == []


def test_revert_keeps_the_owner_private_writer_when_alias_inspection_fails(
    cursor, monkeypatch
):
    from yoke_contracts import harness_settings_revert

    configure_harness_unattended_posture(stream=io.StringIO())
    written = []
    real_writer = harness_settings_revert.write_owner_private

    def recording_writer(target, text):
        written.append(Path(target))
        real_writer(target, text)

    def failing_samefile(*_args):
        raise OSError("synthetic metadata error")

    monkeypatch.setattr(harness_settings_revert, "write_owner_private", recording_writer)
    monkeypatch.setattr(harness_settings_revert.os.path, "samefile", failing_samefile)
    _, failures = revert_recorded()
    assert not failures, failures
    assert cursor in written
    assert is_owner_private_file(cursor)
    assert json.loads(cursor.read_text()) == SYNTHETIC


@pytest.mark.posix_only(reason="POSIX file modes; Windows uses the protected DACL tests below")
def test_install_and_revert_leave_the_config_owner_only(cursor):
    cursor.chmod(0o644)
    previous = os.umask(0o022)
    try:
        configure_harness_unattended_posture(stream=io.StringIO())
        assert stat.S_IMODE(cursor.stat().st_mode) == 0o600
        assert json.loads(cursor.read_text())["authInfo"] == SYNTHETIC["authInfo"]
        _, failures = revert_recorded()
        assert not failures, failures
        assert stat.S_IMODE(cursor.stat().st_mode) == 0o600
        assert json.loads(cursor.read_text()) == SYNTHETIC
    finally:
        os.umask(previous)


@pytest.mark.windows_only(reason="native Windows DACL on the Cursor config")
def test_windows_install_and_revert_keep_the_config_owner_private(cursor):
    owner_private_path.write_owner_private(cursor, json.dumps(SYNTHETIC))
    assert is_owner_private_file(cursor)
    configure_harness_unattended_posture(stream=io.StringIO())
    assert is_owner_private_file(cursor)
    assert json.loads(cursor.read_text())["approvalMode"] == "unrestricted"
    _, failures = revert_recorded()
    assert not failures, failures
    assert is_owner_private_file(cursor)
    assert json.loads(cursor.read_text()) == SYNTHETIC


@pytest.mark.windows_only(reason="native Windows DACL: an inherited ACL gains owner-only protection")
def test_windows_install_protects_a_config_that_inherits_a_shared_acl(cursor):
    subprocess.run(
        ["icacls", str(cursor.parent), "/grant", "*S-1-5-32-545:(OI)(CI)(R)"],
        check=True, capture_output=True,
    )
    shared = cursor.parent / "shared.json"
    shared.write_text("{}", encoding="utf-8")
    assert not is_owner_private_file(shared)
    cursor.unlink()
    cursor.write_text(json.dumps(SYNTHETIC), encoding="utf-8")
    configure_harness_unattended_posture(stream=io.StringIO())
    assert is_owner_private_file(cursor)
    _, failures = revert_recorded()
    assert not failures, failures
    assert is_owner_private_file(cursor)
