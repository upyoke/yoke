"""Install the ``yoke`` skill and named agents as onboarding applies.

Every setup runs this step, a machine-only setup included, so ``/yoke`` and
named agents work in any checkout without Yoke files. It is a named Review
step because it writes into the user's harness folders. A refusal is
reported on the Apply summary with its recovery rather than failing the
apply, since the rest of the machine is set up either way.
"""

from __future__ import annotations

from typing import Any, Mapping

from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness
from yoke_contracts.harness_personal_agents import HARNESS_PERSONAL_AGENTS
from yoke_contracts.machine_skill_agents_install import (
    ensure_skill_and_agents,
    skill_and_agents_ready,
)
from yoke_cli.config import onboard_apply_progress

INSTALL_ACTION = "install-yoke-skill-and-agents"
INSTALL_TARGET = "~/.agents/skills/yoke"
REPORT_KEY = "skill_agents"


def plan_steps() -> list[dict[str, str]]:
    return [{"action": INSTALL_ACTION, "target": INSTALL_TARGET}]


def current() -> bool:
    """Whether every installed harness already has the current skill and agents."""
    installed = [
        harness_id
        for harness_id in HARNESS_PERSONAL_AGENTS
        if machine_hooks_for_harness(harness_id).home_path().is_dir()
    ]
    return bool(installed) and all(
        skill_and_agents_ready(harness_id)[0] for harness_id in installed
    )


def apply(
    *,
    progress: onboard_apply_progress.ProgressCallback | None,
    report: dict[str, Any],
) -> None:
    """Install the skill and agents, recording the outcome on the report."""
    onboard_apply_progress.emit(progress, INSTALL_ACTION, INSTALL_TARGET, "running")
    result = ensure_skill_and_agents()
    onboard_apply_progress.emit(
        progress, INSTALL_ACTION, INSTALL_TARGET, "failed" if result.reason else "done"
    )
    report[REPORT_KEY] = result.to_json()


def summary_lines(fragment: Any) -> tuple[str, ...]:
    """The Apply-summary lines a refusal or a backup owes the operator."""
    if not isinstance(fragment, Mapping):
        return ()
    backups = tuple(
        f"Kept your file at a Yoke path as a backup: {line}" for line in fragment.get("backups") or ()
    )
    if not fragment.get("recovery"):
        return backups
    return (
        f"The yoke skill and named agents were not fully installed: {fragment.get('reason')}",
        *(str(line) for line in fragment.get("refused") or ()),
        str(fragment.get("recovery")),
        *backups,
    )


__all__ = [
    "INSTALL_ACTION",
    "INSTALL_TARGET",
    "REPORT_KEY",
    "apply",
    "current",
    "plan_steps",
    "summary_lines",
]
