"""A new CLI release folder: installer-owned, writable only by it and the OS, readable by its home's readers."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import tempfile

import pytest

from yoke_contracts import windows_release_access as access

USER = "S-1-5-21-1000-2000-3000-1001"
_USERS = "S-1-5-32-545"
_AUTHENTICATED_USERS = "S-1-5-11"
_ANONYMOUS = "S-1-5-7"
_READ_AND_EXECUTE = {"0x1200a9", "FRFX", "FXFR"}


ALLOW, DENY = access.ACCESS_ALLOWED_ACE_TYPE, access.ACCESS_DENIED_ACE_TYPE
OI, CI, NP, IO = 0x01, 0x02, 0x04, 0x08
TREE = OI | CI
_GUESTS = "S-1-5-32-546"
_FULL = f"(A;OICI;FA;;;{USER})(A;OICI;FA;;;S-1-5-18)(A;OICI;FA;;;S-1-5-32-544)"


def test_release_sddl_keeps_full_control_for_owner_and_os_and_reads_for_others():
    entries = [(ALLOW, TREE, 0x1F01FF, sid) for sid in (USER, "S-1-5-18", "S-1-3-4", "S-1-3-0")]
    entries += [(ALLOW, TREE, 0x1200A9, _USERS), (ALLOW, TREE, 0xA0000000, _USERS), (ALLOW, TREE, 0x1301BF, _AUTHENTICATED_USERS)]
    assert access.release_folder_sddl(USER, entries) == (
        f"O:{USER}D:P{_FULL}(A;OICI;0x1200a9;;;{_USERS})(A;OICI;0x1200a9;;;{_AUTHENTICATED_USERS})"
    )


def test_release_sddl_with_no_other_readers_is_owner_private():
    assert access.release_folder_sddl(USER, [(ALLOW, TREE, 0x1F01FF, USER)]) == f"O:{USER}D:P{_FULL}"


def test_release_sddl_copies_a_denied_group_before_any_grant():
    entries = [(ALLOW, TREE, 0x1200A9, _USERS), (DENY, TREE, 0x80000000, _GUESTS), (DENY, TREE, 0x00000116, _AUTHENTICATED_USERS)]
    assert access.release_folder_sddl(USER, entries) == (
        f"O:{USER}D:P(D;OICI;0x120089;;;{_GUESTS}){_FULL}(A;OICI;0x1200a9;;;{_USERS})"
    )


def test_release_sddl_grants_only_the_read_bits_a_reader_had():
    entries = [(ALLOW, TREE, 0x120089, _USERS), (ALLOW, TREE | IO, 0x1200A9, _AUTHENTICATED_USERS)]
    assert access.release_folder_sddl(USER, entries) == (
        f"O:{USER}D:P{_FULL}(A;OICI;0x120089;;;{_USERS})(A;OICI;0x1200a9;;;{_AUTHENTICATED_USERS})"
    )


@pytest.mark.parametrize("flags", [CI, OI, TREE | NP])
def test_release_sddl_ignores_grants_that_do_not_reach_the_whole_tree(flags):
    assert access.release_folder_sddl(USER, [(ALLOW, flags, 0x1200A9, _USERS)]) == f"O:{USER}D:P{_FULL}"


@pytest.mark.parametrize("flags", [OI, CI, TREE | NP])
def test_release_sddl_copies_a_deny_that_reaches_any_child(flags):
    entries = [(ALLOW, TREE, 0x1200A9, _USERS), (DENY, flags, 0x120089, _GUESTS)]
    assert access.release_folder_sddl(USER, entries) == (
        f"O:{USER}D:P(D;OICI;0x120089;;;{_GUESTS}){_FULL}(A;OICI;0x1200a9;;;{_USERS})"
    )


def test_release_sddl_ignores_grants_without_read_access():
    entries = [(ALLOW, TREE, 0x00000116, _USERS), (ALLOW, TREE, 0x00100020, _AUTHENTICATED_USERS)]
    assert access.release_folder_sddl(USER, entries) == f"O:{USER}D:P{_FULL}"


@pytest.mark.parametrize("entry", [(0x06, TREE, 0x1200A9, None), (0x0A, TREE, 0x1200A9, None), (0x0C, TREE, 0x1200A9, None),
                                   (DENY, TREE, 0x1200A9, "S-1-3-0")])
def test_release_sddl_stays_private_when_a_deny_cannot_be_copied(entry):
    assert access.release_folder_sddl(USER, [(ALLOW, TREE, 0x1200A9, _USERS), entry]) == f"O:{USER}D:P{_FULL}"


def _sddl(path: Path) -> str:
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", "(Get-Acl -LiteralPath $env:YOKE_ACL_PATH).Sddl"],
        env={**os.environ, "YOKE_ACL_PATH": str(path)}, capture_output=True, text=True, check=True,
    )
    return result.stdout.strip()


def _grants(sddl: str, sid: str, alias: str) -> list[tuple[str, str]]:
    return re.findall(rf"\(A;([A-Z]*);([^;]+);;;(?:{re.escape(sid)}|{alias})\)", sddl)


@pytest.mark.windows_only(reason="native Windows DACL on a real mkdtemp release folder")
def test_release_folder_reads_follow_inherited_parent_readers_without_write(tmp_path: Path):
    parent = tmp_path / "releases"
    parent.mkdir()
    for grant in (f"*{_USERS}:(OI)(CI)(RX)", f"*{_AUTHENTICATED_USERS}:(OI)(CI)(M)", f"*{_ANONYMOUS}:(RX)",
                  f"*{_GUESTS}:(OI)(CI)(RX)"):
        subprocess.run(["icacls", str(parent), "/grant", grant], check=True, capture_output=True)
    subprocess.run(["icacls", str(parent), "/deny", f"*{_GUESTS}:(OI)(CI)(R)"], check=True, capture_output=True)
    release = Path(tempfile.mkdtemp(prefix="1.2.3-", dir=parent))

    access.share_release_folder(release)

    user = access._Api().current_user_sid()
    # SDDL renders the built-in Administrator account by its alias.
    user_alias = "LA" if user.endswith("-500") else user
    sddl = _sddl(release)
    assert sddl.startswith((f"O:{user}", f"O:{user_alias}")) and "D:P" in sddl
    assert ("OICI", "FA") in _grants(sddl, user, user_alias)
    assert [mask in _READ_AND_EXECUTE for _, mask in _grants(sddl, _USERS, "BU")] == [True]
    assert [mask in _READ_AND_EXECUTE for _, mask in _grants(sddl, _AUTHENTICATED_USERS, "AU")] == [True]
    # A grant the release folder would not inherit stays on the parent.
    assert _grants(sddl, _ANONYMOUS, "AN") == []
    assert re.search(rf"\(D;OICI;[^;]+;;;(?:{_GUESTS}|BG)\)", sddl)
    lease = release / "lease"
    lease.touch()
    inherited = _sddl(lease)
    assert [mask in _READ_AND_EXECUTE for flags, mask in _grants(inherited, _USERS, "BU") if flags == "ID"] == [True]
    from yoke_contracts.windows_others_unwritable_directory import is_others_unwritable_directory

    assert is_others_unwritable_directory(release)
