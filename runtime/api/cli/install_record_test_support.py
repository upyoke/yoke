"""Write a fixture install record into a disposable Git checkout."""

from __future__ import annotations

import subprocess
from pathlib import Path

from yoke_contracts.project_contract.install_manifest import install_manifest_path


def write_install_record(checkout: Path, text: str, encoding: str = "utf-8") -> Path:
    """Make *checkout* a Git checkout if needed and write its install record."""
    checkout.mkdir(parents=True, exist_ok=True)
    if not (checkout / ".git").exists():
        subprocess.run(
            ["git", "init", "-q", "-b", "main", str(checkout)],
            capture_output=True,
            check=True,
        )
    path = install_manifest_path(checkout)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding=encoding)
    return path
