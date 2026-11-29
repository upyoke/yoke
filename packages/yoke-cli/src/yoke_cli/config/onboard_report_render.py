"""Human-readable rendering for onboarding reports."""

from __future__ import annotations

from yoke_cli.config.onboard_path_plan import shell_change_lines

from typing import Any, Dict

from yoke_cli.config import (
    onboard_global_skill,
    onboard_hook_resident,
    onboard_machine_registry,
    onboard_project,
    onboard_reuse_feedback,
    onboard_skill_agents,
)
from yoke_cli.project_install import hook_trust_report
from yoke_contracts.machine_config.schema import POSTGRES_TRANSPORTS

_REUSE_GROUP_LABELS = (
    ("On this machine (~/.yoke)", "machine"),
    ("In the Yoke core database", "core"),
    ("In your project folder", "repo"),
    ("Advanced / admin", "admin"),
)


def render_human(report: Dict[str, Any]) -> str:
    """Render an onboarding report for terminal display."""
    lines = [
        "Yoke setup",
        f"  mode: {report['mode']}",
        f"  project mode: {report.get('project_mode', onboard_project.PROJECT_MODE_MACHINE_ONLY)}",
        f"  config: {report['config_path']}",
        f"  applied: {str(report['applied']).lower()}",
        "",
        "Write plan:",
    ]
    for step in report["plan"]["steps"]:
        lines.append(f"  - {step['action']}: {step['target']}")
    reuse_groups = onboard_reuse_feedback.grouped_lines_for_plan(report)
    labels = _reuse_group_labels_for_report(report)
    if any(reuse_groups.get(key) for _label, key in labels):
        lines.extend(["", "Already detected / reused:"])
        for label, key in labels:
            grouped_lines = reuse_groups.get(key, [])
            if not grouped_lines:
                continue
            lines.append(f"  {label}:")
            lines.extend(f"    - {line}" for line in grouped_lines)
    lines.extend(shell_change_lines(report.get("path_repair")))
    _append_harness_setup(lines, report)
    identity = report["identity"]
    if identity.get("checked"):
        lines.extend(["", f"Identity check: {identity.get('status')}"])
    machine_github = report.get("machine_github")
    if isinstance(machine_github, dict):
        lines.extend(["", f"Machine GitHub: {machine_github.get('choice')}"])
    registry_lines = onboard_machine_registry.summary_lines(
        report.get("machine_registry")
    ) + onboard_global_skill.summary_lines(report.get("global_skill"))
    registry_lines += onboard_skill_agents.summary_lines(report.get("skill_agents"))
    registry_lines += onboard_hook_resident.summary_lines(
        report.get("hook_evaluator")
    )
    if registry_lines:
        lines.append("")
        lines.extend(f"  {line}" for line in registry_lines)
    project_report = report.get("project_onboarding")
    if isinstance(project_report, dict):
        _append_project_handoff(lines, project_report)
    health = report.get("install_health")
    if isinstance(health, dict):
        lines.extend(
            [
                "",
                "Install readiness: "
                + ("ready" if health.get("ready") else "needs attention"),
            ]
        )
        for row in health.get("results", []):
            lines.append(
                f"  {row.get('severity')}: {row.get('hc')} — {row.get('detail')}"
            )
        for step in health.get("pending", []):
            lines.append(f"  {step['detail']}: {', '.join(step['checks'])}")
            lines.append(f"  Next: {step['next_action']}")
        if health.get("error"):
            lines.append(f"  {health['error'].get('code')}: {health['recovery']}")
    lines.extend(["", "Next steps:"])
    lines.extend(f"  - {step}" for step in report["next_steps"])
    lines.append("")
    if not report["applied"]:
        lines.extend(["Rerun with --yes to apply this plan.", ""])
    return "\n".join(lines)


def _reuse_group_labels_for_report(
    report: Dict[str, Any],
) -> tuple[tuple[str, str], ...]:
    plan = report.get("plan") if isinstance(report, dict) else None
    connection = plan.get("connection") if isinstance(plan, dict) else None
    if not isinstance(connection, dict):
        return _REUSE_GROUP_LABELS
    if str(connection.get("transport") or "") not in POSTGRES_TRANSPORTS:
        return _REUSE_GROUP_LABELS
    return tuple(
        ("In the local Yoke database", key) if key == "core" else (label, key)
        for label, key in _REUSE_GROUP_LABELS
    )


def _append_project_handoff(lines: list[str], project_report: dict[str, Any]) -> None:
    lines.extend(["", "Project handoff:"])
    lines.append(f"  operation: {project_report.get('operation')}")
    checkout = project_report.get("checkout")
    if isinstance(checkout, dict):
        lines.append(f"  checkout: {checkout.get('path')}")
    lines.append(f"  applied: {str(project_report.get('applied')).lower()}")
    handoff = project_report.get("handoff")
    if isinstance(handoff, dict):
        lines.append(f"  run id: {handoff.get('run_id')}")
        lines.append(f"  next: {handoff.get('agent_command')}")
    _append_clone_resume(lines, project_report)
    _append_hook_trust(lines, project_report)
    if isinstance(project_report.get("install"), dict):
        _append_harness_setup(lines, project_report["install"])


def _append_harness_setup(lines: list[str], report: dict[str, Any]) -> None:
    setup = report.get("harness_setup") or {}
    if not setup.get("rows"):
        return
    from yoke_harness.harness_setup_reconcile import HarnessSetupRow

    rows = [HarnessSetupRow(**row).line() for row in setup.get("rows", [])]
    if rows:
        lines.extend(["", "Harness setup:", *(f"  {row}" for row in rows)])


def _append_hook_trust(lines: list[str], project_report: dict[str, Any]) -> None:
    """Name the approval each harness re-requires for the glue just written."""
    for line in hook_trust_report.report_lines(project_report.get("install")):
        lines.extend(["", f"  {line}"])


def _append_clone_resume(lines: list[str], project_report: dict[str, Any]) -> None:
    """Append concrete reuse details when a clone apply resumes prior work."""
    resume = project_report.get("clone_resume")
    if not isinstance(resume, dict) or not any(resume.values()):
        return
    project = project_report.get("project")
    project = project if isinstance(project, dict) else {}
    checkout = project_report.get("checkout")
    checkout = checkout if isinstance(checkout, dict) else {}
    lines.extend(["", "Resumed from a prior run:"])
    if resume.get("clone_reused"):
        lines.append(f"  - Reused your existing clone at {checkout.get('path')}")
    if resume.get("repo_reused"):
        lines.append(f"  - Repo {project.get('github_repo')} already existed — reused")
    if resume.get("origin_rehomed"):
        lines.append(
            f"  - Re-pushed {project.get('default_branch')} (resuming a prior run)"
        )


__all__ = ["render_human"]
