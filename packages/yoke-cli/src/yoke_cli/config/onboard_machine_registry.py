"""Put this machine in the control-plane machine registry as onboarding applies.

Apply writes and verifies the connection, registers this machine, then
installs or reuses the relay. For a local destination ``yoke init --local``
already registered it, and this step reports that outcome. Successful registration makes the machine row
available for the relay's first poll and for session launches.

Registration is idempotent, and a refusal is reported on the Apply summary with
its recovery rather than failing the apply: a machine that connected is set up,
whatever the registry decided about it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from yoke_cli.config import credential_repair, onboard_apply_progress
from yoke_contracts.machine_authorization import retired_identity_notice
from yoke_cli.config.machine_registration import (
    REGISTER_RECOVERY_COMMAND,
    register_this_machine,
)

REGISTER_ACTION = "register-machine"
# The registry names this host from its own machine config, so the plan step
# names the host rather than a value that would differ per machine.
REGISTER_TARGET = "this machine"


def plan_steps() -> list[dict[str, str]]:
    return [{"action": REGISTER_ACTION, "target": REGISTER_TARGET}]


def apply(
    config_path: str | Path,
    *,
    progress: onboard_apply_progress.ProgressCallback | None,
    report: dict[str, Any],
    environment: str,
    local_destination: bool = False,
) -> None:
    """Register this machine, recording the outcome on the onboarding report.

    A local destination was registered by ``yoke init --local`` earlier in
    Apply, which left its outcome on the report; this step reports it.
    """
    onboard_apply_progress.emit(progress, REGISTER_ACTION, REGISTER_TARGET, "running")
    if local_destination:
        outcome = report["machine_registry"]
    else:
        outcome = register_this_machine(config_path, environment=environment)
        notices = credential_repair.repair_after_rotation(environment, path=config_path)
        if notices:
            outcome = {**outcome, "notices": notices}
    onboard_apply_progress.emit(
        progress,
        REGISTER_ACTION,
        REGISTER_TARGET,
        "done" if outcome.get("registered") else "failed",
    )
    report["machine_registry"] = outcome


def summary_lines(fragment: Any) -> tuple[str, ...]:
    """The Apply-summary lines a refusal or identity swap owes the operator."""
    if not isinstance(fragment, Mapping):
        return ()
    notices = tuple(fragment.get("notices") or ())
    if fragment.get("registered"):
        retired = fragment.get("retired_machine_id")
        return (retired_identity_notice(str(retired)), *notices) if retired else notices
    reason = str(fragment.get("reason") or "the registry refused this machine")
    return (
        f"This machine is not in the machine registry: {reason}",
        f"Register it with `{REGISTER_RECOVERY_COMMAND}` — "
        "launches refuse an unregistered machine by name.",
        *notices,
    )


__all__ = [
    "REGISTER_ACTION",
    "REGISTER_TARGET",
    "apply",
    "plan_steps",
    "summary_lines",
]
