"""Only a path inside a sibling relay's diagnostics folder names a sibling."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from yoke_contracts.machine_config.relay_instance import RelayInstanceError
from yoke_harness import session_relay_record_ownership
from yoke_harness.session_relay_native_diagnostics import NATIVE_DIAGNOSTIC_DIR_NAME
from yoke_harness.session_relay_record_ownership import sibling_ownership


pytestmark = pytest.mark.windows

OWN = "0123456789abcdef"
SIBLING = "fedcba9876543210"
CAPTURE = "nd-11111111-1111-4111-8111-111111111111.capture"


@pytest.fixture
def instances(tmp_path) -> Path:
    root = tmp_path / "yoke home" / "relay-instances"
    for name in (OWN, SIBLING):
        (root / name / NATIVE_DIAGNOSTIC_DIR_NAME).mkdir(parents=True)
    return root


def _capture(state: Path) -> Path:
    return state / NATIVE_DIAGNOSTIC_DIR_NAME / CAPTURE


def _owned(state_dir: Path, capture: object) -> bool:
    return sibling_ownership(state_dir)({"capture_path": capture})


def test_the_capture_folder_names_the_owner(instances) -> None:
    sibling, own = str(_capture(instances / SIBLING)), str(_capture(instances / OWN))
    assert _owned(instances / OWN, sibling)
    assert not _owned(instances / OWN, own)
    assert _owned(instances / SIBLING, own)
    assert not _owned(instances / SIBLING, sibling)


def test_a_path_that_names_no_relay_is_not_a_siblings(instances) -> None:
    home = instances.parent
    sibling = instances / SIBLING
    for capture in (
        None,
        "",
        7,
        "bad\0path",
        str(Path("relay-instances", SIBLING, NATIVE_DIAGNOSTIC_DIR_NAME, CAPTURE)),
        str(_capture(home / "relay")),
        str(_capture(home / "relay-instances-old" / SIBLING)),
        str(_capture(home.parent / "other home" / "relay-instances" / SIBLING)),
        str(_capture(instances / f"{SIBLING}-old")),
        str(_capture(instances / "backup")),
        str(_capture(sibling / "nested")),
        str(sibling / CAPTURE),
        str(sibling / "native-diagnostics-old" / CAPTURE),
        str(sibling / NATIVE_DIAGNOSTIC_DIR_NAME / "nested" / CAPTURE),
        # Spelled through the sibling's folder, but really this relay's own.
        str(_capture(sibling / ".." / OWN)),
    ):
        assert not _owned(instances / OWN, capture), capture
    assert not sibling_ownership(instances / OWN)({})


def test_a_relay_outside_the_instance_root_has_no_siblings(instances, tmp_path) -> None:
    assert not _owned(tmp_path / "custom", str(_capture(instances / SIBLING)))


def test_a_linked_home_names_the_same_relays(instances, tmp_path) -> None:
    linked = tmp_path / "linked"
    try:
        linked.symlink_to(instances.parent, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"this account cannot create directory links: {exc}")
    root = linked / "relay-instances"
    assert not _owned(instances / OWN, str(_capture(root / OWN)))
    assert _owned(instances / OWN, str(_capture(root / SIBLING)))


@pytest.mark.windows_only(reason="Windows paths ignore case")
def test_windows_path_case_does_not_change_the_owner(instances) -> None:
    own = instances / OWN
    for spell in (str.upper, str.lower):
        assert not _owned(own, spell(str(_capture(own))))
        assert _owned(own, spell(str(_capture(instances / SIBLING))))
        assert not _owned(Path(spell(str(own))), str(_capture(own)))


@pytest.mark.windows_only(reason="Windows short-name filesystem aliases")
def test_windows_short_names_do_not_change_the_owner(instances) -> None:
    import ctypes

    def short(path: Path) -> Path:
        buffer = ctypes.create_unicode_buffer(32768)
        assert ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
        return Path(buffer.value)

    own, sibling = instances / OWN, instances / SIBLING
    if os.path.normcase(short(own)) == os.path.normcase(own):
        pytest.skip("this volume does not create short names")
    for state in (own, short(own)):
        for folder, foreign in ((own, False), (sibling, True)):
            capture = short(folder / NATIVE_DIAGNOSTIC_DIR_NAME) / CAPTURE
            assert _owned(state, str(capture)) is foreign
            assert _owned(state, str(_capture(folder))) is foreign


def test_an_unknown_own_folder_fails_instead_of_claiming(instances, monkeypatch) -> None:
    def unresolved() -> Path:
        raise RelayInstanceError("no connection selected")

    monkeypatch.setattr(session_relay_record_ownership, "relay_state_dir", unresolved)
    check = sibling_ownership(None)
    with pytest.raises(RelayInstanceError, match="no connection selected"):
        check({"capture_path": str(_capture(instances / SIBLING))})
    # A path that names no relay never needs this relay's own folder.
    assert not check({"capture_path": str(instances / CAPTURE)})
