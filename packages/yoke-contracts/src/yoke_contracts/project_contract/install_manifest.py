"""Where a project install records the files it placed.

The record lives in the checkout's common Git directory, at
``<git common dir>/yoke/install-manifest.json``. It sits outside the working
tree, so ``git clean`` never deletes it, and the main checkout and every
linked worktree share the one record. It is machine-local and absent from a
fresh clone or a CI runner, so nothing that classifies a committed file may
consult it.
"""

from __future__ import annotations

from pathlib import Path

from yoke_contracts import terminal_detached_process
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.refusal_recovery import compose_refusal

INSTALL_RECORD_DIR = "yoke"
INSTALL_RECORD_NAME = "install-manifest.json"


class InstallRecordUnavailable(ProjectInstallError):
    """The folder is not the root of a Git checkout, so it has no record."""


def _checkout_and_record(folder: Path) -> tuple[Path, Path] | None:
    """The working-tree root holding *folder* and its record path, or None."""
    try:
        result = terminal_detached_process.run(
            [
                "git",
                "-C",
                str(folder),
                "rev-parse",
                "--show-toplevel",
                "--git-common-dir",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
    except (OSError, UnicodeError):
        return None
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != 2 or not all(lines):
        return None
    common = Path(lines[1])
    # Git prints the common directory relative to the folder it ran in.
    if not common.is_absolute():
        common = folder / common
    record = common.resolve() / INSTALL_RECORD_DIR / INSTALL_RECORD_NAME
    return Path(lines[0]).resolve(), record


def install_manifest_path(checkout: str | Path) -> Path:
    """Return the install record path for the Git checkout rooted at *checkout*."""
    root = Path(checkout).expanduser().resolve()
    located = _checkout_and_record(root)
    if located is None or located[0] != root:
        raise InstallRecordUnavailable(
            compose_refusal(
                f"install_record_requires_git_checkout: {root} is not the root "
                "of a Git checkout, and the install record lives in the "
                "checkout's common Git directory.",
                recovery=(
                    "Run the command from the checkout's root folder "
                    "(`git rev-parse --show-toplevel`), or run `git init` in "
                    "that folder and then `yoke project install`."
                ),
            )
        )
    return located[1]


def enclosing_install_manifest(folder: str | Path) -> tuple[Path, Path] | None:
    """Return the checkout root holding *folder* and its existing record.

    ``None`` when *folder* is outside Git or that checkout has no record.
    """
    located = _checkout_and_record(Path(folder).expanduser().resolve())
    if located is None or not located[1].is_file():
        return None
    return located


def has_install_manifest(checkout: str | Path) -> bool:
    """Whether *checkout* is a Git checkout root whose install record exists."""
    root = Path(checkout).expanduser().resolve()
    located = _checkout_and_record(root)
    return located is not None and located[0] == root and located[1].is_file()


def remove_install_manifest(checkout: str | Path) -> None:
    """Delete the record and its folder once that folder is empty."""
    path = install_manifest_path(checkout)
    path.unlink(missing_ok=True)
    try:
        path.parent.rmdir()
    except OSError:
        pass  # Absent, or another Yoke file still lives there.


__all__ = [
    "InstallRecordUnavailable",
    "enclosing_install_manifest",
    "has_install_manifest",
    "install_manifest_path",
    "remove_install_manifest",
]
