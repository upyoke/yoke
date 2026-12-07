"""Serialized, validated machine-config mutation primitives."""

from __future__ import annotations

from functools import wraps
import json
from pathlib import Path
from typing import Any, Callable, TypeVar
import uuid

from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.config import machine_config_file
from yoke_contracts.machine_config import runtime as machine_runtime
from yoke_contracts.machine_config import schema as contract
from yoke_contracts.machine_config.retired_keys import strip_retired_keys
from yoke_contracts.machine_config.paths import (
    MachineConfigOwnershipError,
    assert_write_owned,
)


class MachineConfigWriteError(RuntimeError):
    """The requested machine-config mutation cannot be applied."""


_Result = TypeVar("_Result")


def serialized_mutation(
    operation: Callable[..., _Result],
) -> Callable[..., _Result]:
    """Serialize one complete config read-modify-replace transaction.

    A ``check=True`` call previews the transaction: it writes nothing, so it
    runs the same ownership guard but takes no lock (which would create the
    lock file).
    """

    @wraps(operation)
    def locked(*args: Any, **kwargs: Any) -> _Result:
        cfg_path = machine_config.config_path(kwargs.get("path"))
        try:
            assert_write_owned(cfg_path)
            if kwargs.get("check"):
                return operation(*args, **kwargs)
            with machine_config_file.exclusive_lock(cfg_path):
                return operation(*args, **kwargs)
        except (
            machine_config.MachineConfigError,
            machine_config_file.MachineConfigFileError,
            MachineConfigOwnershipError,
        ) as exc:
            raise MachineConfigWriteError(str(exc)) from exc

    return locked


def load_payload(path: str | Path | None) -> tuple[dict[str, Any], Path]:
    """Load the selected config, starting a fresh document when empty."""
    cfg_path = machine_config.config_path(path)
    payload = machine_config.load_config(path)
    if not payload:
        payload = {"schema_version": contract.SCHEMA_VERSION}
    return payload, cfg_path


@serialized_mutation
def _seed_machine_config(*, path: str | Path | None = None, machine_id: str | None = None) -> None:
    """Seed a fresh, unconfigured config document once, when none exists yet."""
    payload, cfg_path = load_payload(path)
    if not cfg_path.is_file():
        if machine_id is not None:
            payload[contract.MACHINE_ID_KEY] = machine_id
        write_payload(payload, cfg_path, allow_unconfigured=True)


def ensure_local_machine_identity(*, path: str | Path | None = None) -> str:
    """Seed config and its machine id the first time either one is missing.

    A fresh install has no document yet for the runtime identity helper to
    attach an id to; seed one first through the same validated, atomic
    writer used elsewhere. An existing document, however populated, is left
    untouched, and the runtime helper still resolves and self-heals the id
    under its own lock — this only guarantees the precondition it requires.
    """
    _seed_machine_config(path=path)
    try:
        return machine_runtime.ensure_machine_id(path)
    except machine_runtime.MachineConfigError as exc:
        raise MachineConfigWriteError(str(exc)) from exc



def bind_draft_machine_identity(
    machine_id: str, *, replacing: str | None = None, path: str | Path | None = None
) -> str:
    """Persist the UUID already bound to an authorization before it can register."""
    _seed_machine_config(path=path, machine_id=machine_id)
    try:
        return machine_runtime.bind_draft_machine_id(machine_id, path, replacing=replacing)
    except machine_runtime.MachineConfigError as exc:
        raise MachineConfigWriteError(str(exc)) from exc


def replace_retired_machine_identity(
    retired_machine_id: str, *, path: str | Path | None = None
) -> str:
    """Give this computer a new machine UUID after its old one was retired.

    Only the retired id is swapped, under the identity owner's lock, so a
    concurrent connect that already replaced it keeps that replacement. The
    retired row and its history stay in the registry untouched.
    """
    try:
        return machine_runtime.replace_retired_machine_id(retired_machine_id, path)
    except machine_runtime.MachineConfigError as exc:
        raise MachineConfigWriteError(str(exc)) from exc


def write_payload(
    payload: dict[str, Any],
    cfg_path: Path,
    *,
    allow_unconfigured: bool = False,
    seed_machine_id: bool = True,
) -> None:
    """Validate and atomically replace one machine-config payload.

    ``allow_unconfigured`` supports machine-local preparation before a
    connection is selected and retirement of the last connection. Neither
    operation may invent authority just to persist directories or identity.
    The shape stays an error for ``yoke status``, where an unconfigured
    machine should be reported. Set ``seed_machine_id=False`` for writes
    that must preserve the presence or absence of an existing identity.
    Retired keys are dropped on the next config write.
    """
    try:
        assert_write_owned(cfg_path)
    except MachineConfigOwnershipError as exc:
        raise MachineConfigWriteError(str(exc)) from exc
    if seed_machine_id and contract.MACHINE_ID_KEY not in payload:
        payload[contract.MACHINE_ID_KEY] = str(uuid.uuid4())
    strip_retired_keys(payload)
    tolerated = (
        {"active_env_required", "connections_required"}
        if allow_unconfigured and not payload.get("connections")
        else set()
    )
    errors = [
        issue
        for issue in contract.validate_payload(payload)
        if issue.severity == "error" and issue.code not in tolerated
    ]
    if errors:
        detail = "\n".join(
            f"  - {issue.code}: {issue.message}"
            + (f" ({issue.path})" if issue.path else "")
            for issue in errors
        )
        raise MachineConfigWriteError(
            f"refusing to write invalid machine config:\n{detail}"
        )
    machine_config_file.atomic_write_text(
        cfg_path,
        json.dumps(payload, indent=2) + "\n",
    )


__all__ = [
    "MachineConfigWriteError",
    "ensure_local_machine_identity",
    "load_payload",
    "replace_retired_machine_identity",
    "serialized_mutation",
    "write_payload",
]
