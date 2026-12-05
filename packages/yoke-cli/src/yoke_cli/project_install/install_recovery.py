"""Durable recovery record for an interrupted install.

``.yoke/install-pending.json`` names the clone excludes the run may add and
the planned bytes of every path it may write, so a rerun can finish a killed
install and clear the temp files its atomic writes left behind.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


from yoke_cli.project_install import checkout_gate, clone_excludes
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.files import assert_resolved_targets_within

PENDING_REL = ".yoke/install-pending.json"


def atomic_text(path: Path, content: str) -> None:
    name = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_file() and not path.is_symlink():
            os.chmod(name, path.stat().st_mode & 0o777)
        os.replace(name, path)
    except OSError as exc:
        raise ProjectInstallError(
            f"install_write_failed: could not atomically write {path}. "
            "Restore filesystem space/permissions, then rerun yoke project "
            "install; the prior file and interrupted-apply record are preserved."
        ) from exc
    finally:
        if name is not None:
            Path(name).unlink(missing_ok=True)


def pending_record(root: Path) -> dict[str, Any]:
    assert_resolved_targets_within(root, [PENDING_REL], context="install recovery")
    path = root / PENDING_REL
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if (
            not isinstance(value, dict)
            or set(value) - {"checkout", clone_excludes.KEY}
            or "checkout" not in value
        ):
            raise ValueError("invalid recovery record")
        checkout = value["checkout"]
        if not isinstance(checkout, dict) or not all(
            isinstance(k, str)
            and isinstance(v, list)
            and v
            and all(isinstance(s, str) for s in v)
            for k, v in checkout.items()
        ):
            raise ValueError("invalid checkout states")
        assert_resolved_targets_within(
            root, checkout, context="install recovery checkout"
        )
        clone_excludes.validate_entries(value.get(clone_excludes.KEY, []), source="install recovery")
        return value
    except (OSError, ValueError) as exc:
        raise ProjectInstallError(
            "install_recovery_unreadable: interrupted-apply record cannot be read. "
            "Preserved files; restore .yoke/install-pending.json from the failed "
            "apply or ask the control-plane operator to reconcile the install."
        ) from exc


def begin(root: Path, checkout: dict[str, list[str]], manifest: dict[str, Any]) -> dict:
    """Record the planned path states and own the base excludes before writing."""
    value: dict[str, Any] = {"checkout": dict(checkout)}
    previous = pending_record(root)
    for rel, states in previous.get("checkout", {}).items():
        value["checkout"][rel] = sorted(set(states) | set(value["checkout"].get(rel, [])))

    # Keep exclude ownership recoverable until the manifest is written.
    prior = [
        *manifest.get(clone_excludes.KEY, []),
        *previous.get(clone_excludes.KEY, []),
    ]

    def record(added: list[str]) -> None:
        value[clone_excludes.KEY] = list(dict.fromkeys([*prior, *added]))
        atomic_text(root / PENDING_REL, json.dumps(value, sort_keys=True) + "\n")

    added = []
    if checkout_gate.is_git_checkout(root):
        wanted = (*clone_excludes.ENTRIES, "/" + PENDING_REL)
        added = clone_excludes.append(root, wanted, before_write=record)
    else:
        record([])
    return {"added": added, "owned": value[clone_excludes.KEY]}


def finish(root: Path) -> None:
    """Drop the recovery record once the install record is written."""
    (root / PENDING_REL).unlink(missing_ok=True)


def clear_staging_leftovers(root: Path) -> None:
    """Delete temp files a killed atomic write left beside its planned paths."""
    from yoke_cli.project_install import recovery_checkout as planned

    expected = pending_record(root).get("checkout", {})
    if expected:
        planned.remove_staging_leftovers(root, expected)
