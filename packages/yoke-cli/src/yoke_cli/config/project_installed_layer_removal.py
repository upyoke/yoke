"""Remove a Yoke operating layer a project checkout arrived with.

``yoke project uninstall`` removes a layer this machine installed, which it
reads from the machine-local install manifest. A repository that arrived with
a layer already committed has no such manifest, so this module removes what
:mod:`project_installed_layer` scanned instead: the layer's own directories
and adapters go, and the regions Yoke merged into files a project co-owns —
the managed Markdown block, the harness hook entries — are stripped while the
rest of those files stays untouched.

Like install, the removal leaves Git alone: a layer path Git tracks is the
project's history and stays exactly as it is, and nothing is staged or
committed. Only untracked layer files are taken out; the report names the
tracked ones it kept.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yoke_contracts.project_contract.managed_block import block_span
from yoke_contracts.project_contract import installed_layer_scan as layer
from yoke_cli.project_install.git_boundary import TrackedPaths


@dataclass
class LayerRemovalReport:
    """What the removal took out of the checkout, and what Git kept."""

    tracked: TrackedPaths
    removed_paths: list[str] = field(default_factory=list)
    tracked_paths_preserved: list[str] = field(default_factory=list)

    def keeps(self, rel: str) -> bool:
        if self.tracked.covers(rel):
            self.tracked_paths_preserved.append(rel)
            return True
        return False

    def as_dict(self) -> dict[str, Any]:
        return {
            "removed_paths": list(self.removed_paths),
            "removed_path_count": len(self.removed_paths),
            "tracked_paths_preserved": sorted(set(self.tracked_paths_preserved)),
        }


def remove(root: str | Path) -> dict[str, Any]:
    """Remove the layer ``root`` carries; report what was taken out.

    Removing nothing is a valid outcome — a checkout with no layer reports an
    empty removal rather than failing.
    """
    checkout = Path(str(root)).expanduser()
    scan = layer.scan(checkout)
    report = LayerRemovalReport(TrackedPaths.read(checkout))
    for group in scan.groups:
        target = checkout / group.rel
        if group.kind == layer.KIND_DIRECTORY:
            _remove_tree(target, group.rel, report)
        elif group.kind == layer.KIND_ADAPTERS:
            for adapter in layer.adapter_paths(target):
                _remove_file(adapter, f"{group.rel}/{adapter.name}", report)
        elif group.kind == layer.KIND_FILE:
            _remove_file(target, group.rel, report)
        elif group.kind == layer.KIND_MARKDOWN_BLOCK:
            _strip_managed_block(target, group.rel, report)
        elif group.kind == layer.KIND_HOOK_ENTRIES:
            _strip_hook_entries(target, group.rel, report)
    _prune_empty_parents(checkout, report.removed_paths)
    return report.as_dict()


def _remove_tree(target: Path, rel: str, report: LayerRemovalReport) -> None:
    if target.is_symlink():
        if not report.keeps(rel):
            target.unlink()
            report.removed_paths.append(rel)
        return
    if not target.is_dir():
        return
    if not report.tracked.covers(rel):
        shutil.rmtree(target)
        report.removed_paths.append(rel)
        return
    # Partly tracked: take only the untracked files out from under it.
    report.keeps(rel)
    checkout = target.parents[len(Path(rel).parts) - 1]
    for parent, _dirs, names in os.walk(target):
        for name in names:
            path = Path(parent) / name
            _remove_file(path, path.relative_to(checkout).as_posix(), report)


def _remove_file(target: Path, rel: str, report: LayerRemovalReport) -> None:
    if not (target.is_file() or target.is_symlink()) or report.keeps(rel):
        return
    target.unlink()
    report.removed_paths.append(rel)


def _strip_managed_block(target: Path, rel: str, report: LayerRemovalReport) -> None:
    """Cut the managed block out, deleting a file the block was all of."""
    if report.keeps(rel):
        return
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    span = block_span(text)
    if span is None:
        return
    start, end = span
    remaining = (text[:start] + text[end:]).strip()
    if remaining:
        target.write_text(remaining + "\n", encoding="utf-8")
    else:
        target.unlink()
    report.removed_paths.append(rel)


def _strip_hook_entries(target: Path, rel: str, report: LayerRemovalReport) -> None:
    """Drop Yoke's hook entries, leaving every other entry where it was."""
    if report.keeps(rel):
        return
    locations = layer.hook_entry_locations(target)
    if not locations:
        return
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return
    hooks = payload.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event, index in reversed(locations):
        entries = hooks.get(event)
        if isinstance(entries, list) and index < len(entries):
            del entries[index]
    for event in [name for name, entries in hooks.items() if not entries]:
        del hooks[event]
    if not hooks:
        del payload["hooks"]
    if payload:
        # Key order is the project's, not ours: this file is theirs and only
        # the entries Yoke merged in are being taken back out.
        target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    else:
        target.unlink()
    report.removed_paths.append(rel)


def _prune_empty_parents(checkout: Path, removed_paths: list[str]) -> None:
    """Drop directories the removal emptied, never the checkout itself."""
    for rel in sorted(removed_paths, key=lambda value: value.count("/"), reverse=True):
        parent = (checkout / rel).parent
        while parent != checkout and parent.is_dir():
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent


__all__ = ["LayerRemovalReport", "remove"]
