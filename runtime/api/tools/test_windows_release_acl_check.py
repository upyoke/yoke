"""The installer proofs' release-access check accepts only the access the installer fix sets."""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.api.tools import windows_release_acl_check as check

USER = "S-1-5-21-1-2-3-1001"
OTHER = "S-1-5-21-1-2-3-1002"
SY, BA, OW = "S-1-5-18", "S-1-5-32-544", "S-1-3-4"
FA, RX = 0x1F01FF, 0x1200A9
TREE, INHERITED = 0x03, 0x10
FIXED_FOLDER = (USER, True, [(0, TREE, FA, USER), (0, TREE, FA, SY), (0, TREE, FA, BA), (0, TREE, RX, OTHER)])
FIXED_LEASE = (BA, False, [(0, INHERITED, FA, USER), (0, INHERITED, FA, SY), (0, INHERITED, FA, BA)])


def _problems(monkeypatch, folder, lease=FIXED_LEASE):
    release = Path("releases/1.2.3-abc")
    monkeypatch.setattr(check, "describe", lambda path: lease if path.name == "lease" else folder)
    return check.release_access_problems(release, USER)


def test_the_fixed_release_passes(monkeypatch):
    assert _problems(monkeypatch, FIXED_FOLDER) == []


def test_an_owner_rights_release_from_mkdtemp_fails(monkeypatch):
    folder = (USER, True, [(0, TREE, FA, OW), (0, TREE, FA, SY), (0, TREE, FA, BA)])
    lease = (USER, False, [(0, INHERITED, FA, SY), (0, INHERITED, FA, BA), (0, INHERITED, FA, OW)])
    assert _problems(monkeypatch, folder, lease) == [
        "release folder has no explicit inheritable full-control entry for the installing user",
        f"release folder grants write access to {OW}",
        "lease does not inherit full control for the installing user",
    ]


def test_an_administrators_owned_release_fails(monkeypatch):
    folder = (BA, True, FIXED_FOLDER[2])
    assert _problems(monkeypatch, folder) == [f"release folder owner is {BA}, not the installing user {USER}"]


@pytest.mark.parametrize("kind", [0x00, 0x05, 0x09])
def test_any_other_writer_fails(monkeypatch, kind):
    sid = OTHER if kind == 0 else None
    folder = (USER, True, [*FIXED_FOLDER[2], (kind, TREE, 0x1301BF, sid)])
    writer = OTHER if kind == 0 else f"ACE type {kind:#x}"
    assert _problems(monkeypatch, folder) == [f"release folder grants write access to {writer}"]


def test_an_inherited_or_unprotected_user_entry_fails(monkeypatch):
    folder = (USER, False, [(0, TREE | INHERITED, FA, USER), (0, TREE, FA, SY), (0, TREE, FA, BA)])
    assert _problems(monkeypatch, folder) == [
        "release folder DACL is not protected",
        "release folder has no explicit inheritable full-control entry for the installing user",
    ]
