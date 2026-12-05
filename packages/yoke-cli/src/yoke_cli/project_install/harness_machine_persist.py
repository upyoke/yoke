"""Persist this machine's harness hook evidence to the control plane."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from yoke_contracts.machine_config.runtime import (
    MachineConfigError,
    ensure_machine_id,
)


def persist_harness_report(
    repo_root: Path,
    project_id: int,
    install_report: Dict[str, Any],
) -> None:
    """Collect local evidence and upsert it. Fail-soft."""
    from yoke_cli.commands._helpers import call_dispatcher, ensure_handlers_loaded
    from yoke_cli.transport.dispatcher import build_actor
    from yoke_cli.project_install.harness_inventory import (
        collect_harness_inventory,
        collect_pack_prerequisite_inventory,
    )
    from yoke_contracts.api.function_call import TargetRef

    payload_reports: List[Dict[str, Any]] = collect_harness_inventory(repo_root)
    if not payload_reports:
        return
    # Onboard register-machine only reads an already-present id. First
    # install and refresh can reach persist with a config file that never
    # received one. ensure_machine_id mints that UUID once under lock and
    # does not replace a valid id.
    try:
        machine_id = ensure_machine_id()
    except MachineConfigError as exc:
        install_report.setdefault("warnings", []).append(
            "harness machine report was not persisted: "
            f"{exc}. Write this machine's config first (`yoke setup`), "
            "then retry install or `yoke harness machine-report upsert`. "
            "The server does not guess a machine."
        )
        return
    ensure_handlers_loaded()
    response = call_dispatcher(
        function_id="harness.machine_report.upsert",
        target=TargetRef(kind="global"),
        payload={
            "project_id": int(project_id),
            "machine_id": machine_id,
            "reports": payload_reports,
            "pack_prerequisites": collect_pack_prerequisite_inventory(repo_root),
        },
        actor=build_actor(session_id=None),
    )
    if not response.success:
        message = (
            response.error.message
            if response.error is not None
            else "harness.machine_report.upsert failed"
        )
        install_report.setdefault("warnings", []).append(
            f"harness machine report was not persisted: {message}"
        )
