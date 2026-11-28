"""Retire installer lines an older install appended to the root ``.gitignore``.

Install no longer edits ``.gitignore``; the clone exclude file keeps its
local entries out of Git. :func:`remove_entry` drops exactly one line an
earlier install owned, preserving every other byte.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

def remove_entry(
    repo_root: str | Path, entry: str, *, created_file: bool = False,
) -> dict[str, Any]:
    """Remove one owned *entry* line, preserving all foreign text."""
    path = _gitignore(repo_root, "root ignore removal")
    if not path.is_file():
        return {"removed": False, "deleted_file": False}
    text = path.read_text(encoding="utf-8")
    kept = []
    removed = False
    for line in text.splitlines(keepends=True):
        if not removed and line.strip() == entry:
            removed = True
            continue
        kept.append(line)
    if not removed:
        return {"removed": False, "deleted_file": False}
    remainder = "".join(kept)
    if created_file and not remainder:
        path.unlink()
        return {"removed": True, "deleted_file": True}
    path.write_text(remainder, encoding="utf-8", newline="")
    return {"removed": True, "deleted_file": False}


def _gitignore(repo_root: str | Path, context: str) -> Path:
    root = Path(repo_root).expanduser().resolve()
    from yoke_cli.project_install.files import assert_resolved_targets_within

    assert_resolved_targets_within(root, [".gitignore"], context=context)
    return root / ".gitignore"


def _has_entry(text: str, entry: str) -> bool:
    return any(line.strip() == entry for line in text.splitlines())


__all__ = [
    "remove_entry",
]
