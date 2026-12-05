"""Seed project contract files and rewrite recorded ones."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

from yoke_cli.project_install.files import (
    assert_resolved_targets_within,
    load_manifest,
    sha256_text,
    write_manifest,
)
from yoke_contracts.project_contract.install_error import ProjectInstallError


def apply_contract_files(
    repo_root: Path,
    entries: List[Dict[str, str]],
    old_contract: Dict[str, str],
) -> Tuple[Dict[str, str], List[str], List[str], List[str]]:
    """Seed-if-missing pass over contract entries.

    Returns ``(contract_map, written, existing, adopted)``. ``contract_map``
    carries the seeded sha256 for every installer-created file — including
    prior installs' entries whose paths have since left the bundle, so
    uninstall can still remove an untouched seeded file. Files already
    present are reported in ``existing`` and never written.

    An unrecorded existing file that is byte-identical to the current seed
    is *adopted* (recorded as installer-owned): it is indistinguishable
    from the seed, so a later uninstall removing it loses nothing. This
    also re-adopts tracking lost when a manifest rewrite by an older CLI
    dropped the ``contract_files`` key. Pre-existing files whose content
    differs by even a byte are never recorded, so uninstall preserves them.
    """
    assert_resolved_targets_within(
        repo_root,
        [*(entry["path"] for entry in entries), *old_contract],
        context="contract file mutation",
    )
    contract_map = dict(old_contract)
    written: List[str] = []
    existing: List[str] = []
    adopted: List[str] = []
    for entry in entries:
        rel, content = entry["path"], entry["content"]
        target = repo_root / rel
        if target.exists():
            existing.append(rel)
            if rel not in contract_map and target.is_file():
                try:
                    current = target.read_bytes().decode("utf-8")
                except (OSError, UnicodeDecodeError):
                    current = None
                if current is not None and sha256_text(current) == sha256_text(
                    content
                ):
                    contract_map[rel] = sha256_text(content)
                    adopted.append(rel)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="")
        contract_map[rel] = sha256_text(content)
        written.append(rel)
    return contract_map, written, existing, adopted


def write_recorded_contract_file(repo_root: Path, rel: str, content: str) -> None:
    """Rewrite an installer-owned contract file and move its record with it.

    Uninstall removes a contract file only while it still hashes to its
    record, so a later Yoke write to that file is Yoke's own content and the
    record must follow it in the same step. A path with no record was never
    installed by Yoke; it is refused before anything is written.
    """
    assert_resolved_targets_within(
        repo_root, [rel], context="recorded contract file write"
    )
    manifest = load_manifest(repo_root)
    records = (manifest or {}).get("contract_files") or {}
    if rel not in records:
        raise ProjectInstallError(
            f"contract_file_unrecorded: {rel} has no record in the install record, "
            "so Yoke did not install it and will not overwrite it. Run "
            "`yoke project install` to record the installed layer (delete "
            f"{rel} first to let Yoke reseed it), then resume setup."
        )
    target = repo_root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="")
    manifest["contract_files"] = {**records, rel: sha256_text(content)}
    write_manifest(repo_root, manifest)


__all__ = [
    "apply_contract_files",
    "write_recorded_contract_file",
]
