"""Shared helpers for onboard wizard write-plan classifier tests."""

from __future__ import annotations

from pathlib import Path

from yoke_cli.config import onboard_report
from yoke_cli.config import onboard_wizard_steps as steps

# The scaffold line goes on to name Codex's writes only when Codex is here.
SCAFFOLD_LINE = (
    "Install the Yoke project scaffold (.yoke/), kept out of Git status "
    "through the clone's .git/info/exclude, and trust the project folder "
    "in each installed harness"
)
TOOL_PERMISSIONS_LINE = (
    "Allow Yoke's tools in .claude/settings.local.json, .cursor/cli.json "
    "and .cursor/sandbox.json (keeps your other settings; skips a file Git tracks)"
)


def has_scaffold_line(repo: list[str]) -> bool:
    return any(line.startswith(SCAFFOLD_LINE) for line in repo)


def step_target(plan: dict, action: str) -> str:
    for step in plan["steps"]:
        if step["action"] == action:
            return step["target"]
    raise AssertionError(f"no {action} step in plan")


def repo_lines(plan: dict, project_mode: str) -> list[str]:
    """Friendly repo-bucket lines for a ``build_plan`` output.

    ``classify_plan`` consumes the wrapped report shape ``finish_body`` passes it
    (``{"project_mode": ..., "plan": <build_plan output>}``), so wrap the plan the
    same way before classifying.
    """
    report = {"project_mode": project_mode, "plan": plan}
    return steps.classify_plan(report)["repo"]


def machine_lines(plan: dict, project_mode: str) -> list[str]:
    report = {"project_mode": project_mode, "plan": plan}
    return steps.classify_plan(report)["machine"]


def build_plan(project_inputs: dict, project_mode: str) -> dict:
    return onboard_report.build_plan(
        Path("/home/.yoke/config.json"),
        "prod",
        "https://api.test",
        {"kind": "token_file", "path": "/home/.yoke/secrets/prod.token"},
        {"kind": "prompt"},
        "quick",
        project_mode=project_mode,
        project_inputs=project_inputs,
        machine_github={"choice": "skip"},
    )


def assert_post_checkout_install_destinations(plan: dict, project_mode: str) -> None:
    """Assert Finish review names each file and setting project install writes."""
    repo = repo_lines(plan, project_mode)
    assert has_scaffold_line(repo)
    assert TOOL_PERMISSIONS_LINE in repo
