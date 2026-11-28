"""Read-only Git questions the installer asks about a checkout.

Install, refresh and uninstall never stage, commit or move a ref; see
:mod:`yoke_cli.project_install.git_boundary`.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts import terminal_detached_process


def is_git_checkout(repo_root: Path) -> bool:
    try:
        result = run_git(repo_root, "rev-parse", "--is-inside-work-tree")
    except OSError:
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def porcelain(repo_root: Path) -> list[str]:
    result = run_git(
        repo_root,
        "status",
        "--porcelain",
        "--untracked-files=all",
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "git status failed"
        raise ProjectInstallError(f"could not inspect working tree: {detail}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def run_git(repo_root: Path, *args: str, encoding: str | None = None) -> subprocess.CompletedProcess[str]:
    return terminal_detached_process.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        encoding=encoding,
        check=False,
    )


__all__ = [
    "is_git_checkout",
    "porcelain",
    "run_git",
]
