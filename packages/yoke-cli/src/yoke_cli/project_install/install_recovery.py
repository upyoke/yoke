"""Positive ownership proof and durable recovery for interrupted installs."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


from yoke_cli.project_install import checkout_gate, clone_excludes
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.files import (
    assert_safe_bundle_paths,
    assert_resolved_targets_within,
    sha256_text,
)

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
            "refresh; the prior file and interrupted-apply record are preserved."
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
            or set(value) - {"files", "checkout", clone_excludes.KEY}
            or not {"files", "checkout"} <= set(value)
        ):
            raise ValueError("invalid recovery record")
        files = value["files"]
        checkout = value["checkout"]
        if not isinstance(files, dict) or not all(
            isinstance(k, str)
            and isinstance(v, str)
            and len(v) == 64
            and all(c in "0123456789abcdef" for c in v)
            for k, v in files.items()
        ):
            raise ValueError("invalid file digests")
        assert_safe_bundle_paths(files)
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


def pending(root: Path) -> dict[str, str]:
    return pending_record(root).get("files", {})


def plan(root: Path, bundle: dict[str, Any], prior: dict[str, Any]) -> dict[str, Any]:
    """Refuse real edits; missing files and positively proven drift are repairable."""
    incoming = {e["path"]: sha256_text(e["content"]) for e in bundle["files"]}
    previous = dict(prior.get("files") or {})
    interrupted = pending(root)
    missing, changed = [], []
    from yoke_cli.project_install.released_bundle_files import ReleasedBundleFiles

    archives = ReleasedBundleFiles()
    previous.update(archives.retired_agent_hashes(root, set(previous) | set(incoming)))
    for rel in sorted(set(previous) | set(incoming)):
        baseline = previous.get(rel)
        target = root / rel
        if not target.is_file():
            if rel in previous:
                missing.append(rel)
            continue
        try:
            content = target.read_bytes().decode("utf-8")
        except (OSError, UnicodeError) as exc:
            raise ProjectInstallError(
                f"install_drift_unreadable: {rel} cannot be compared. "
                "Restore its recorded UTF-8 content, then rerun project refresh."
            ) from exc
        digest = sha256_text(content)
        if baseline == digest:
            continue
        changed.append(rel)
        if digest in {incoming.get(rel), interrupted.get(rel)}:
            previous[rel] = digest
            continue
        if archives.proves(rel, target.read_text(encoding="utf-8")):
            previous[rel] = digest
            continue
        raise ProjectInstallError(
            f"install_drift_local_edits: {rel} differs from the install record "
            "and has no bundle or released-file proof. Preserved all files. "
            "Save the local edits outside installer-owned paths, restore the "
            "recorded release bytes, then rerun yoke project refresh. "
            "If this linked worktree lacks .yoke/install-manifest.json, run "
            "yoke project refresh --manifest-from "
            "<main checkout>/.yoke/install-manifest.json."
        )
    return {
        "missing": sorted(missing),
        "changed": sorted(changed),
        "interrupted": bool(interrupted),
        "candidate": incoming,
        "prior_files": previous,
    }


def begin(root: Path, plan: dict[str, Any], manifest: dict[str, Any]) -> dict:
    value = {"files": plan["candidate"], "checkout": plan["checkout"]}
    previous = pending_record(root)
    if previous.get("files") == value["files"]:
        for rel, states in previous["checkout"].items():
            value["checkout"][rel] = sorted(
                set(states) | set(value["checkout"].get(rel, []))
            )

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


def record_manifest(root: Path, content: str) -> None:
    """Authorize the exact completed manifest before its atomic replacement."""
    value = pending_record(root)
    if not value:
        return
    rel = ".yoke/install-manifest.json"
    states = set(value["checkout"].get(rel, []))
    states.add(sha256_text(content))
    value["checkout"][rel] = sorted(states)
    atomic_text(root / PENDING_REL, json.dumps(value, sort_keys=True) + "\n")


def finish(root: Path, hashes: dict[str, str], *, clear_pending: bool = True) -> None:
    for rel, expected in hashes.items():
        target = root / rel
        if (
            not target.is_file()
            or sha256_text(target.read_bytes().decode("utf-8")) != expected
        ):
            raise ProjectInstallError(
                f"install_apply_incomplete: {rel} does not match the completed "
                "install record. Rerun yoke project refresh; the interrupted "
                "apply record was retained."
            )
    if clear_pending:
        (root / PENDING_REL).unlink(missing_ok=True)


def clear_staging_leftovers(root: Path) -> None:
    """Delete temp files a killed atomic write left beside its planned paths."""
    from yoke_cli.project_install import recovery_checkout as planned

    expected = pending_record(root).get("checkout", {})
    if expected:
        planned.remove_staging_leftovers(root, expected)
