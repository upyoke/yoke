"""A setup step that reports its own failure ends incomplete in the run record.

The skill-and-agents step reports ``failed`` through progress and returns its
cause and recovery as the report's ``skill_agents`` fragment; the run record
must end that step (not leave it running) and keep the fragment.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_cli.commands.adapters import onboard_apply
from yoke_cli.config import onboard_apply_report
from yoke_contracts.onboard_destinations import DESTINATION_LOCAL

STEP = ("install-yoke-skill-and-agents", "~/.agents/skills/yoke")
FRAGMENT = {
    "lines": [],
    "reason": "harness_file_install_failed",
    "recovery": "run `yoke doctor run --only harness-setup --fix` to retry",
    "refused": ["harness_file_install_failed: could not install the yoke skill"],
    "backups": ["/home/person/.codex/agents/yoke-engineer.toml moved aside to /home/person/.codex/yoke-backups/x"],
}


@pytest.fixture(autouse=True)
def machine_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "home"))


@pytest.mark.parametrize("status", ["failed", "incomplete"])
def test_a_failed_step_ends_incomplete_and_the_record_keeps_its_fragment(monkeypatch, status):
    def build_report(**kwargs):
        kwargs["progress"](*STEP, "running")
        kwargs["progress"](*STEP, status)
        return {"skill_agents": FRAGMENT}

    monkeypatch.setattr(onboard_apply.onboard_config, "build_report", build_report)
    preview = {"plan": {"steps": [{"action": STEP[0], "target": STEP[1]}]}}
    report = onboard_apply._run_locked_apply(
        preview, {"destination": DESTINATION_LOCAL}, {}, install_health=False,
    )

    record = json.loads(Path(report["apply_report"]["path"]).read_text(encoding="utf-8"))
    [step] = record["steps"]
    assert step["status"] == onboard_apply_report.STATUS_INCOMPLETE
    assert record["skill_agents"] == FRAGMENT
