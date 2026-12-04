"""Which relay on this machine owns a native's custody record or launch handle.

Relays for different connections share those records and report the same relay
id, but each server knows only the attempts, launches and sessions it created.
Any other server's "not found" answer says nothing about a record, so only the
relay that started a native may report it and spend its record. Checks that
protect a running process still read every record on the machine.

A relay writes each capture under its own state folder, so ``capture_path``
already names the owner. A relay holds back a record in a sibling's diagnostics
folder, and one whose owner it cannot check: spending another relay's record
loses it. A missing, legacy, malformed or unrecognized path names no owner.

A changed connection name, config path or linked home gives a relay a new
folder, so it holds back the records of its old one.
"""

from __future__ import annotations

import errno
from functools import cache
import logging
import os
from pathlib import Path
import re
from typing import Any, Callable, Iterable, Mapping

from yoke_contracts.machine_config.relay_instance import RELAY_STATE_ROOT_NAME
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_harness.session_relay_native_diagnostics import NATIVE_DIAGNOSTIC_DIR_NAME
from yoke_harness.session_relay_schedule import relay_state_dir


HeldBack = Callable[[Mapping[str, Any]], bool]

_LOGGER = logging.getLogger(__name__)
# No such folder, or a name no folder can have: its spelling is all there is.
_NO_SUCH_FOLDER = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EINVAL, errno.ENAMETOOLONG}
)


def _resolved(path: Path) -> Path:
    try:
        # Strict, because a lenient resolve hides folders it could not read.
        return path.resolve(strict=True)
    except OSError as exc:
        if exc.errno not in _NO_SUCH_FOLDER:
            raise
    return path.resolve()


def _same_folder(left: Path, right: Path) -> bool:
    if os.path.normcase(left) == os.path.normcase(right):
        return True
    try:
        # Filesystem identity sees through case, short names and links.
        return os.path.samefile(left, right)
    except OSError as exc:
        if exc.errno not in _NO_SUCH_FOLDER:
            raise
        return False


def _in_sibling_diagnostics(folder: Path, state_dir: Path | None) -> bool:
    try:
        folder = _resolved(folder)
    except ValueError:
        return False  # Malformed: no folder can have this name.
    owner = folder.parent
    if (
        os.path.normcase(folder.name) != NATIVE_DIAGNOSTIC_DIR_NAME
        or not re.fullmatch(r"[0-9a-f]{16}", os.path.normcase(owner.name))
        or os.path.normcase(owner.parent.name) != RELAY_STATE_ROOT_NAME
    ):
        return False
    own = _resolved(state_dir or relay_state_dir())
    return _same_folder(owner.parent, own.parent) and not _same_folder(owner, own)


def records_held_back(state_dir: Path | None) -> HeldBack:
    """Return one pass's check for records this relay must not report or spend.

    ``state_dir`` is the asking relay's own state folder. Records share a few
    capture folders, so each folder is checked, and any failure logged, once
    per pass. A failure holds back its own records, never the rest of the poll.
    """

    @cache
    def held_folder(folder: Path) -> bool:
        try:
            return _in_sibling_diagnostics(folder, state_dir)
        except (OSError, RuntimeError, ValueError) as exc:
            _LOGGER.warning(compose_refusal(
                f"relay_record_owner_unchecked: kept the records in {folder}: {exc}",
                recovery="Check that this relay's connection resolves with "
                "`yoke relay status` and that its user can read both that "
                "folder and the relay's state folder; the next poll checks again",
            ))
            return True

    def held_back(record: Mapping[str, Any]) -> bool:
        raw = record.get("capture_path")
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            return False
        return held_folder(Path(raw).parent)

    return held_back


def sessions_held_back(
    records: Iterable[Mapping[str, Any]], state_dir: Path | None
) -> frozenset[str]:
    """Return every session id named by a record this relay holds back."""
    held_back = records_held_back(state_dir)
    return frozenset(
        str(record.get(key) or "").strip()
        for record in records
        if held_back(record)
        for key in ("target_session_id", "native_session_id")
    ) - {""}


__all__ = ["HeldBack", "records_held_back", "sessions_held_back"]
