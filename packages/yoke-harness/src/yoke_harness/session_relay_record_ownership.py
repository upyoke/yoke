"""Which relay on this machine owns a native's custody record or launch handle.

Relays for different connections share those records and report the same relay
id, but each server knows only the attempts, launches and sessions it created.
Any other server's "not found" answer says nothing about a record, so only the
relay that started a native may report it and spend its record. Checks that
protect a running process still read every record on the machine.

A relay writes each capture under its own state folder, so ``capture_path``
already names the owner. Only a path that provably sits in a sibling relay's
diagnostics folder is foreign; a missing, legacy or unrecognized path is not.
"""

from __future__ import annotations

from functools import cache
import os
from pathlib import Path
import re
from typing import Any, Callable, Iterable, Mapping

from yoke_contracts.machine_config.relay_instance import RELAY_STATE_ROOT_NAME
from yoke_harness.session_relay_native_diagnostics import NATIVE_DIAGNOSTIC_DIR_NAME
from yoke_harness.session_relay_schedule import relay_state_dir


SiblingOwned = Callable[[Mapping[str, Any]], bool]


def _same_folder(left: Path, right: Path) -> bool:
    try:
        # Filesystem identity sees through case, short names and links.
        return os.path.samefile(left, right)
    except OSError:
        return os.path.normcase(left) == os.path.normcase(right)


def _in_sibling_diagnostics(folder: Path, state_dir: Path | None) -> bool:
    try:
        folder = folder.resolve()
        owner = folder.parent
        if (
            os.path.normcase(folder.name) != NATIVE_DIAGNOSTIC_DIR_NAME
            or not re.fullmatch(r"[0-9a-f]{16}", os.path.normcase(owner.name))
            or os.path.normcase(owner.parent.name) != RELAY_STATE_ROOT_NAME
        ):
            return False
    except (OSError, RuntimeError, ValueError):
        return False
    # A relay that cannot name its own folder must fail, not claim the record.
    own = (state_dir or relay_state_dir()).resolve()
    return _same_folder(owner.parent, own.parent) and not _same_folder(owner, own)


def sibling_ownership(state_dir: Path | None) -> SiblingOwned:
    """Return one pass's check for records a sibling of this relay owns.

    ``state_dir`` is the asking relay's own state folder. Records share a few
    capture folders, so each folder is resolved once per pass.
    """

    @cache
    def in_sibling(folder: Path) -> bool:
        return _in_sibling_diagnostics(folder, state_dir)

    def sibling_owned(record: Mapping[str, Any]) -> bool:
        raw = record.get("capture_path")
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            return False
        return in_sibling(Path(raw).parent)

    return sibling_owned


def sibling_owned_sessions(
    records: Iterable[Mapping[str, Any]], state_dir: Path | None
) -> frozenset[str]:
    """Return every session id named by a record that a sibling relay owns."""
    sibling_owned = sibling_ownership(state_dir)
    return frozenset(
        str(record.get(key) or "").strip()
        for record in records
        if sibling_owned(record)
        for key in ("target_session_id", "native_session_id")
    ) - {""}


__all__ = ["SiblingOwned", "sibling_ownership", "sibling_owned_sessions"]
