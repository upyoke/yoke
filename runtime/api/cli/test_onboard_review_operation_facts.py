"""Review describes applicable writes, prior effects and native launch posture."""

from yoke_contracts.testing.real_home_isolation import set_home

import io
import json
import tomllib

import pytest
from textual.widgets import Static

from yoke_cli.config import onboard_plan_labels as labels
from yoke_cli.config import onboard_post_checkout_plan as checkout_plan
from yoke_cli.config import onboard_project, onboard_wizard_plan_review as review
from yoke_cli.config import onboard_wizard_review_steps as steps
from yoke_cli.config import onboard_wizard_steps as screen_steps
from yoke_cli.config.onboard_permission_review import (
    permission_summary, SETUP_PERMISSION_DISCLOSURE,
)
from yoke_contracts import harness_unattended_posture as posture
from yoke_contracts.harness_machine_hooks import (
    MACHINE_HOOKS_PLAN_ACTION,
    installed_machine_hooks,
)
from yoke_contracts.claude_posture_install import (
    configure_claude_app_bypass_permissions,
)
from yoke_contracts.codex_hook_trust_store import mint_installed_checkout_trust
from yoke_contracts.harness_folder_trust_grant import grant_folder_trust
from yoke_contracts.session_control import launch_permission_bypass as bypass


@pytest.fixture
def machine(monkeypatch, tmp_path):
    set_home(monkeypatch, str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "custom-codex"))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return tmp_path


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("desktop_present", [False, True])
def test_desktop_disclosure_matches_applicability(
    machine, monkeypatch, platform, desktop_present
):
    monkeypatch.setattr(posture.sys, "platform", platform)
    (machine / ".claude").mkdir()
    desktop = posture.claude_config_path()
    if desktop_present:
        desktop.parent.mkdir(parents=True)
        desktop.write_text("{}")
    summary = posture.posture_plan_summary()
    assert (str(desktop) in summary) == desktop_present
    assert (
        configure_claude_app_bypass_permissions(stream=io.StringIO()) == desktop_present
    )
    assert desktop.exists() == desktop_present


def test_codex_review_paths_and_keys_match_real_project_writes(machine):
    config = posture.codex_config_path()
    config.parent.mkdir()
    config.write_text('approval_policy = "on-request"\nsandbox_mode = "read-only"\n')
    checkout = machine / "project"
    hooks = checkout / ".codex/hooks.json"
    hooks.parent.mkdir(parents=True)
    hooks.write_text(
        json.dumps(
            {
                "hooks": {
                    "SessionStart": [
                        {
                            "hooks": [
                                {
                                    "type": "command",
                                    "command": "yoke hook evaluate SessionStart",
                                }
                            ]
                        }
                    ]
                }
            }
        )
    )
    planned = checkout_plan.post_checkout_steps(
        onboard_project.PROJECT_MODE_LOCAL_CHECKOUT,
        {"checkout": str(checkout)},
    )
    assert [row["action"] for row in planned] == [
        "project-install-scaffold",
        "project-install-tool-permissions",
        "project-write-board-art",
    ]
    line = labels.friendly_line(planned[0]["action"], planned[0]["target"])
    assert ".codex/hooks.json" in line and ".git/info/exclude" in line
    assert str(config) in line
    assert "trusted_hash" in line and "trust_level" in line
    assert (
        "when adding folder trust, also set approval_policy and sandbox_mode "
        "to unattended values if they are missing or different"
    ) in line
    grant_folder_trust(checkout, harnesses=("codex",))
    result = mint_installed_checkout_trust(checkout)
    assert result.changed
    parsed = tomllib.loads(config.read_text())
    assert parsed["projects"][str(checkout)]["trust_level"] == "trusted"
    assert parsed["approval_policy"] == posture.CODEX_APPROVAL_POLICY
    assert parsed["sandbox_mode"] == posture.CODEX_SANDBOX_MODE
    assert "trusted_hash" in config.read_text()
    machine_hooks = labels.friendly_line("install-machine-hooks", "~/.codex/hooks.json")
    assert str(config.parent / "hooks.json") in machine_hooks
    assert str(config) in machine_hooks and "trusted_hash" in machine_hooks
    summary = posture.posture_plan_summary()
    assert str(config) in summary


def test_absent_codex_does_not_promise_machine_trust_writes(machine):
    line = labels.friendly_line("project-install-scaffold", "")
    assert "Codex is absent: no Codex config or hook-trust writes" in line
    assert "codex:" not in posture.posture_plan_summary()


@pytest.mark.parametrize("codex_present", [False, True])
def test_setup_screen_and_agent_review_explain_harness_writes(machine, codex_present):
    (machine / ".claude").mkdir()
    (machine / ".cursor").mkdir()
    if codex_present:
        posture.codex_config_path().parent.mkdir()
    plan = {
        "plan": {
            "steps": [
                posture.posture_plan_step(),
                *(
                    {"action": MACHINE_HOOKS_PLAN_ACTION, "target": spec.display_path()}
                    for spec in installed_machine_hooks()
                ),
                {"action": "project-install-scaffold", "target": ""},
            ]
        }
    }
    screen = screen_steps.finish_body(plan, show_all=True)
    prompt = steps.review_prompt(
        plan,
        step="finish",
        problems=[],
        notes=[],
        machine_github_saved=False,
        show_all=True,
        status_lines=[],
    )
    assert prompt.key == "review.confirm"
    screen_text = "\n".join(
        str(widget.render()) for widget in screen if isinstance(widget, Static)
    )
    for rendered in (screen_text, "\n".join(prompt.detail_lines)):
        assert (
            "Setup fills in missing settings and replaces settings that ask for approval."
            in rendered
        )
        assert "restore its previous value" in rendered
        assert "claude-code: ~/.claude/settings.json permissions.defaultMode" in rendered
        assert "cursor: ~/.cursor/cli-config.json approvalMode" in rendered
        assert "Only a key that is absent is written" not in rendered
        expected_hooks = 3 if codex_present else 2
        assert rendered.count(
            "ordinary sessions do not register or receive server messages."
        ) == expected_hooks
        assert "Machine guards run locally." in rendered
        assert (
            "YOKE_ENV or YOKE_SESSION_LAUNCH_CONTEXT enables the registration route."
            in rendered
        )
        assert "If Yoke catches an error checking the folder, it also uses that route." in rendered
        assert "sessions outside a project register and run machine guards" not in rendered
        if codex_present:
            assert f"codex: {posture.codex_config_path()} approval_policy" in rendered
            assert (
                "when adding folder trust, also set approval_policy and sandbox_mode"
                in rendered
            )
            assert "preserve configured values" not in rendered
        else:
            assert "Codex is absent: no Codex config or hook-trust writes" in rendered


def test_worker_disclosure_matches_native_declarations():
    compact = permission_summary(expanded=False)
    assert compact == []
    assert "sandbox" in SETUP_PERMISSION_DISCLOSURE[1]
    assert "hook-trust" in SETUP_PERMISSION_DISCLOSURE[1]
    expanded = "\n".join(permission_summary(expanded=True))
    for harness in ("claude-code", "codex", "cursor"):
        for argument in bypass.cli_bypass_arguments(harness):
            assert argument in expanded
    for key, value in bypass.codex_thread_bypass_parameters().items():
        assert f"{key}={value}" in expanded


def test_summary_stays_compact_and_expansion_has_complete_facts(machine):
    config = posture.codex_config_path()
    config.parent.mkdir()
    plan = {
        "plan": {
            "steps": [
                {"action": "set-active-env", "target": "prod"},
                {"action": "project-install-scaffold", "target": ""},
            ]
        }
    }
    summary = "\n".join(
        str(widget.render()) for widget in review.render_plan_summary(plan)
    )
    expanded = "\n".join(
        str(widget.render()) for widget in review.render_write_plan(plan)
    )
    assert "2 changes" in summary and "Machine:" in summary and "Project:" in summary
    assert str(config) not in summary
    assert str(config) in expanded and "trusted_hash" in expanded
    assert steps.review_rows(plan, [], False, False)[1].label == "Show all changes"
    assert steps.review_rows(plan, [], False, True)[1].label == "Show summary"


def test_review_distinguishes_prior_path_writes(machine):
    plan = {
        "plan": {
            "path_repair": {
                "changed_files": ["/home/user/.profile"],
                "login_verified": True,
            },
            "steps": [{"action": "set-active-env", "target": "prod"}],
        }
    }
    prompt = steps.review_prompt(
        plan,
        step="finish",
        problems=[],
        notes=[],
        machine_github_saved=False,
        show_all=False,
        status_lines=[],
    )
    assert "already" in prompt.subtitle and "PATH" in prompt.subtitle
    assert "Cancel keeps" in prompt.subtitle
    assert all("update-shell-path" not in line for line in prompt.detail_lines)


def test_prior_shell_file_inventory_stays_behind_show_all(monkeypatch):
    from types import SimpleNamespace
    from yoke_cli.config import onboard_wizard_finish_flow as finish

    monkeypatch.setattr(finish, "machine_finish_lines", lambda _result: [])
    flow = finish.FinishBodyFlow()
    flow.result = SimpleNamespace(
        path_repair={"changed_files": ["/home/person/.profile"]},
        yoke_token_verification=None,
        hosting_verification=None,
    )
    assert flow._review_status_lines() == []
    assert any(
        "/home/person/.profile" in line
        for line in flow._review_status_lines(show_all=True)
    )
