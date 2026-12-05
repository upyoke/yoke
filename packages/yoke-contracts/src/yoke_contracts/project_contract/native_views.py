"""Native harness paths kept as views onto render-owned trees.

A harness discovers some content only at a fixed native path. An installed
project gets ``.claude/skills/yoke`` as a view onto ``.agents/skills/yoke``.
``platform_links`` chooses a symlink, a junction or a copy, so drift compares
content, not link targets.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional


def native_agents_link_target(target_root: Path, out_dir: Path, native_dir: Path) -> str:
    """Relative link target from the native path's parent."""
    return os.path.relpath(target_root / out_dir, target_root / native_dir.parent)


def _same_content(source: Path, destination: Path) -> bool:
    """Copies and junctions have the same drift contract as symlinks."""
    if source.is_file():
        return destination.is_file() and source.read_bytes() == destination.read_bytes()
    if not source.is_dir() or not destination.is_dir():
        return False
    expected = {p.relative_to(source) for p in source.rglob("*")}
    actual = {p.relative_to(destination) for p in destination.rglob("*")}
    return expected == actual and all(
        (destination / rel).is_dir() if (source / rel).is_dir()
        else (destination / rel).is_file()
        and (source / rel).read_bytes() == (destination / rel).read_bytes()
        for rel in expected
    )


def ensure_native_agents_link(
    target_root: Path,
    out_dir: Path,
    native_dir: Path,
    *,
    dry_run: bool,
    before_write: Optional[Callable[[Path], None]] = None,
) -> tuple[str, str]:
    """Create or refresh a render-owned native path using the shared OS layer.

    ``before_write`` sees the native path just before it is replaced, so a
    caller can refuse a write outside its authority.
    """
    from yoke_contracts.platform_fs import remove_tree
    from yoke_contracts.platform_links import link

    path = target_root / native_dir
    source = target_root / out_dir
    target = native_agents_link_target(target_root, out_dir, native_dir)
    if not native_agents_link_drift(target_root, out_dir, native_dir):
        return "skip", target
    if dry_run:
        return "would-write", target
    if before_write is not None:
        before_write(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        remove_tree(path)
    link(source, path)
    return "write", target


def native_agents_link_drift(
    target_root: Path, out_dir: Path, native_dir: Path,
) -> list[str]:
    """Compare native content, including copies made without symlink privilege."""
    path = target_root / native_dir
    if not path.exists():
        return [f"missing: {native_dir.as_posix()}"]
    if not _same_content(target_root / out_dir, path):
        return [f"drift: {native_dir.as_posix()}"]
    return []


class SourceViewError(RuntimeError):
    """The checkout's sources cannot produce its native harness views."""


def refresh_source_native_views(root: Path) -> List[str]:
    """Recreate missing or stale native views of a Yoke source checkout.

    Returns the native paths it rewrote. Outside a Yoke source checkout this
    does nothing: there machine setup owns the harness's native paths.
    """
    if not is_yoke_source_checkout(root):
        return []
    changed: List[str] = []
    for native_dir, out_dir in NATIVE_AGENT_LINKS:
        if not (root / out_dir).exists():
            raise SourceViewError(
                f"source_view_source_unreadable: {out_dir.as_posix()} (source of "
                f"{native_dir.as_posix()}). Restore it from git and run "
                "`yoke agents render`."
            )
        action, _target = ensure_native_agents_link(root, out_dir, native_dir, dry_run=False)
        if action == "write":
            changed.append(native_dir.as_posix())
    return changed


__all__ = [
    "ensure_native_agents_link",
    "native_agents_link_drift",
    "native_agents_link_target",
    "refresh_source_native_views",
]
