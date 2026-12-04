"""Apply machine-local runtime directories, posture, registry, and relay."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from yoke_contracts import harness_unattended_posture
from yoke_cli.config import harness_posture_install
from yoke_cli.config import onboard_global_skill
from yoke_cli.config import onboard_skill_agents
from yoke_cli.config import onboard_hook_resident
from yoke_cli.config import onboard_machine_setup
from yoke_cli.config import onboard_apply_progress
from yoke_cli.config import onboard_machine_registry
from yoke_cli.config import onboard_session_relay


def apply(
    *,
    config_path: Path,
    reuse: Mapping[str, Any],
    progress: onboard_apply_progress.ProgressCallback | None,
    report: dict[str, Any],
    local_destination: bool,
    environment: str,
    error_cls=RuntimeError,
) -> None:
    onboard_machine_setup.setup_directories(config_path, reuse=reuse, progress=progress)
    onboard_machine_setup.setup_wsl(report, error_cls=error_cls)
    onboard_machine_setup.setup_browser(progress, report, error_cls=error_cls)
    step = (harness_unattended_posture.POSTURE_PLAN_ACTION, "detected")
    onboard_apply_progress.emit(progress, *step, "running")
    setup = harness_posture_install.apply_reported(progress=progress)
    report["harness_setup"] = setup.payload()
    onboard_apply_progress.emit(progress, *step, "failed" if setup.failed else "done")
    onboard_machine_registry.apply(
        config_path, progress=progress, report=report,
        environment=None if local_destination else environment,
    )
    onboard_session_relay.apply(
        progress,
        report,
        local_destination=local_destination,
        config_path=config_path,
        environment=environment,
    )
    onboard_global_skill.apply(progress=progress, report=report)
    onboard_skill_agents.apply(progress=progress, report=report)
    # Last, so the first harness session meets a warm evaluator.
    onboard_hook_resident.apply(progress=progress, report=report)


__all__ = ["apply"]
