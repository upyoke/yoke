"""Yoke-owned machine secret storage helpers."""

from __future__ import annotations

from yoke_contracts.owner_private_path import write_owner_private
from yoke_contracts.machine_config.directories import create_private_directory

import os
from pathlib import Path

from yoke_contracts.machine_config import runtime as machine_config
from yoke_contracts.machine_config import schema as contract
from yoke_contracts.stdin_input import StdinUnavailable, read_stdin_text


class MachineSecretError(RuntimeError):
    """Machine secret input or storage failed."""


def store_machine_secret(name: str, suffix: str, secret: str) -> Path:
    value = secret.strip()
    if not value:
        raise MachineSecretError(f"{suffix} is empty")
    path = secret_path(name, suffix)
    _write_secret(path, value)
    return path


def read_secret_file(path: str | Path, label: str) -> str:
    selected = Path(path).expanduser()
    if not selected.is_file():
        raise MachineSecretError(f"{label} file is missing: {selected}")
    try:
        value = selected.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise MachineSecretError(f"{label} file is unreadable: {selected}") from exc
    if not value:
        raise MachineSecretError(f"{label} file is empty: {selected}")
    return value


def read_stdin_secret(label: str) -> str:
    try:
        value = read_stdin_text(f"the {label}").strip()
    except StdinUnavailable as exc:
        raise MachineSecretError(str(exc)) from None
    if not value:
        raise MachineSecretError(f"no {label} on stdin")
    return value


def replace_secret_file(path: str | Path, label: str, secret: str) -> Path:
    value = secret.strip()
    if not value:
        raise MachineSecretError(f"{label} is empty")
    selected = Path(path).expanduser()
    create_private_directory(selected.parent)
    _write_secret(selected, value)
    return selected


def secret_path(name: str, suffix: str) -> Path:
    return _secret_path(name, suffix, create_parent=True)


def secret_path_no_create(name: str, suffix: str) -> Path:
    return _secret_path(name, suffix, create_parent=False)


def _secret_path(name: str, suffix: str, *, create_parent: bool) -> Path:
    safe = "".join(
        char if char.isalnum() or char in "._-" else "_" for char in name.strip()
    ).strip("._-")
    if not safe:
        raise MachineSecretError("secret name must include a filesystem-safe label")
    directory = (
        secrets_dir()
        if create_parent
        else machine_config.yoke_home() / contract.SECRETS_DIR_NAME
    )
    return directory / f"{safe}.{suffix}"


def secrets_dir() -> Path:
    directory = machine_config.yoke_home() / contract.SECRETS_DIR_NAME
    create_private_directory(directory)
    return directory


def _write_secret(path: Path, secret: str) -> None:
    _refuse_unisolated_test_write(path)
    write_owner_private(path, (secret + "\n").encode("utf-8"))


def _refuse_unisolated_test_write(path: Path) -> None:
    """Refuse to write a secret into the real machine home under test.

    A real incident: an unisolated test wrote a stub token over the operator's
    live ``~/.yoke/secrets/prod.token``, 401-ing every prod call. Under
    pytest the writer must target an isolated home (set ``YOKE_MACHINE_HOME``
    to a temp dir, as ``runtime/api/conftest.py`` does); writing into the real
    home is refused so a test can never clobber real credentials.
    """
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return
    real_home = (Path.home() / ".yoke").resolve()
    try:
        path.resolve().relative_to(real_home)
    except (ValueError, OSError):
        return
    raise MachineSecretError(
        f"refusing to write a secret into the real machine home under test "
        f"({path}); set YOKE_MACHINE_HOME to a temp dir to isolate the test"
    )


__all__ = [
    "MachineSecretError",
    "replace_secret_file",
    "read_secret_file",
    "read_stdin_secret",
    "secret_path",
    "secret_path_no_create",
    "secrets_dir",
    "store_machine_secret",
]
