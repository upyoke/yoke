"""Setup install facts retained by the private durable apply report.

A resumed setup keeps a layer an earlier attempt installed in the same
physical checkout instead of asking whether to remove it.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
from typing import Any, Iterator, Mapping

from yoke_contracts import terminal_detached_process
from yoke_contracts.project_contract.install_manifest import install_manifest_path

_ACTIVE: ContextVar[Any] = ContextVar("setup_report_writer", default=None)
RECEIPTS_KEY = "installed_checkouts"


@contextmanager
def recording(writer: Any) -> Iterator[None]:
    token = _ACTIVE.set(writer)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def _git(root: Path, *args: str):
    return terminal_detached_process.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def record_destination(root: Path, github_repo: str) -> None:
    """Save the actual destination as soon as remote choreography succeeds."""
    writer = _ACTIVE.get()
    if writer is None or not github_repo:
        return
    checkout = writer.payload.get("checkout_path")
    if checkout and Path(checkout).expanduser().resolve() == root.resolve():
        writer.payload["target_github_repo"] = github_repo
        writer.write()


def checkout_binding(root: Path) -> dict[str, Any]:
    """Bind proof to this physical checkout, its project and its source."""
    root = root.resolve()
    git_dir = _git(root, "rev-parse", "--absolute-git-dir")
    if git_dir.returncode:
        return {}
    try:
        manifest = json.loads(install_manifest_path(root).read_text(encoding="utf-8"))
        project_id = manifest["project_id"]
        if type(project_id) is not int or project_id <= 0:
            return {}
        directory = Path(git_dir.stdout.strip()).stat()
        checkout = root.stat()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        return {}
    source = _git(root, "config", "--get", "remote.origin.url").stdout.strip()
    return {
        "checkout": str(root),
        "device": checkout.st_dev,
        "inode": checkout.st_ino,
        "git_device": directory.st_dev,
        "git_inode": directory.st_ino,
        "project_id": project_id,
        "source_digest": hashlib.sha256(source.encode()).hexdigest(),
    }


def record_installed(root: Path, *, writer=None) -> None:
    """Record that this setup run installed the layer in this checkout."""
    writer = writer or _ACTIVE.get()
    binding = checkout_binding(root) if writer is not None else {}
    if not binding:
        return
    receipts = writer.payload.setdefault(RECEIPTS_KEY, [])
    if binding not in receipts:
        receipts.append(binding)
        writer.write()


def installed_here(root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    """The binding a setup report proves it installed here, or ``{}``."""
    binding = checkout_binding(root)
    receipts = payload.get(RECEIPTS_KEY)
    if binding and isinstance(receipts, list) and binding in receipts:
        return binding
    return {}
