# ruff: noqa: F401, E402
"""Shared setup for tests in this directory."""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from yoke_cli.project_install.runner import ProjectInstallError, apply_bundle

from yoke_contracts.project_contract.install_manifest import install_manifest_path
from yoke_core.domain.project_install_test_helpers import (
    DEFAULT_FILES,
    make_bundle,
)



def git_checkout(root: Path) -> Path:
    """Make *root* a Git checkout: the install record lives in its Git directory."""
    import subprocess

    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "-q", "-b", "main", str(root)], check=True, capture_output=True
    )
    return root


def record_path(root: Path) -> Path:
    """The checkout's install record path, with its folder created for a write."""
    path = install_manifest_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _tree_bytes(root: Path) -> dict[str, bytes | str]:
    snapshot = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        snapshot[rel] = (
            f"symlink:{path.readlink()}"
            if path.is_symlink()
            else path.read_bytes()
            if path.is_file()
            else "directory"
        )
    return snapshot
