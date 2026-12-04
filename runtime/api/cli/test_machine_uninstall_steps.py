"""Failure isolation, backup safety, and reuse of teardown surfaces."""

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from yoke_cli.config import machine_uninstall_steps as steps
from yoke_cli.config.machine_uninstall_inventory import Inventory, UninstallError
from yoke_contracts import harness_settings_ledger as ledger
from yoke_harness.hooks.machine_hooks import ensure_machine_hooks


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "machine"
    home.mkdir()
    config = home / "config.json"
    config.write_text("{}")
    value = Inventory(
        home,
        config,
        (tmp_path / "project",),
        ("remote",),
        True,
        "local",
        ((tmp_path / "server", "self-host"),),
    )
    calls, handoff_events = [], []
    handoff = SimpleNamespace(
        log=tmp_path / "result.log",
        releases=tmp_path / "uv-tools" / "yoke-cli-releases",
        arm=lambda: handoff_events.append("armed"),
        cancel=lambda: handoff_events.append("cancelled"),
    )
    monkeypatch.setattr(steps, "command", lambda args: calls.append(args))
    monkeypatch.setattr(steps.machine_uninstall_browsers, "stop", lambda emit: None)
    monkeypatch.setattr(
        steps.machine_uninstall_relays, "remove_saved_services", lambda home: None
    )
    monkeypatch.setattr(
        steps, "stop_resident", lambda: calls.append(["hook evaluator"])
    )
    monkeypatch.setattr(
        steps.machine_uninstall_workers, "stop", lambda envs: calls.append(["workers"])
    )
    monkeypatch.setattr(
        steps.machine_uninstall_detached, "prepare", lambda home: handoff
    )
    return value, calls, handoff_events


def test_complete_cleanup_removes_home_and_hands_off_cli(machine, tmp_path):
    value, calls, handoff = machine
    machine_id = "fbb54e97-e976-4abf-bd0d-3b50442b0f96"
    value.config.write_text(json.dumps({"machine_id": machine_id}))
    output = []
    assert steps.remove(value, value.projects, output.append) == 0
    assert not value.home.exists()
    assert calls[0][:3] == ["project", "uninstall", str(value.projects[0])]
    assert "--check" in calls[0]
    assert calls[1] == ["--env", "remote", "relay", "uninstall"]
    assert calls[2] == ["workers"]
    assert ["hook evaluator"] in calls
    assert ["ui", "down"] in calls
    assert ["local-postgres", "stop"] in calls
    teardown = next(args for args in calls if args[:2] == ["self-host", "teardown"])
    assert "--destroy-universe" in teardown and "--yes" in teardown
    assert handoff == ["armed"]
    assert "handed off" in output[-4]
    assert str(tmp_path / "uv-tools" / "yoke-cli-releases") in output[-4]
    assert output[-2].startswith(steps.NOT_REMOVED) and output[-1] == steps.UV_REMOVAL
    assert "Push the project-uninstall commits" not in output[-2]
    assert f"`yoke machine retire {machine_id} --confirm`" in output[-2]
    assert "uv cache clean" in steps.UV_REMOVAL and "uv tool dir" in steps.UV_REMOVAL


def test_running_browser_stops_uninstall_before_any_change(machine, monkeypatch):
    value, calls, handoff = machine

    def still_open(emit):
        raise UninstallError("uninstall_browser_running: port 9222")

    monkeypatch.setattr(steps.machine_uninstall_browsers, "stop", still_open)
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert calls == [] and not handoff and value.config.is_file()
    assert output[0].startswith("browsers: failed") and "uninstall_browser_running" in output[0]
    assert output[-1].startswith("Uninstall summary: 0 done, 1 skipped, 1 failed")


def test_evaluator_stop_failure_retains_home_and_cli(machine, monkeypatch):
    value, _calls, handoff = machine

    def fail():
        raise RuntimeError("YOKE_HOOK_RESIDENT_STOP_TIMEOUT")

    monkeypatch.setattr(steps, "stop_resident", fail)
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert value.home.exists()
    assert not handoff
    assert any("hook evaluator: failed" in line for line in output)


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_retired_alias_relay_failure_retains_recovery(machine, monkeypatch, platform):
    value, _, handoff = machine
    value = replace(value, relay_envs=())
    monkeypatch.setattr(steps.sys, "platform", platform)

    def fail(home):
        assert home == value.home
        raise UninstallError("uninstall_relay_not_stopped")

    monkeypatch.setattr(steps.machine_uninstall_relays, "remove_saved_services", fail)
    output = []
    assert steps.remove(value, (), output.append) == 1
    assert value.config.is_file() and not handoff
    assert any("saved relay services: failed" in line for line in output)


def test_windows_without_connections_removes_saved_relay_tasks(machine, monkeypatch):
    value, _, handoff = machine
    value = replace(value, relay_envs=())
    monkeypatch.setattr(steps.sys, "platform", "win32")
    monkeypatch.setattr(steps, "_report_windows_path", lambda emit: None)
    homes = []
    monkeypatch.setattr(
        steps.machine_uninstall_relays, "remove_saved_services", homes.append
    )
    output = []
    assert steps.remove(value, (), output.append) == 0
    assert homes == [value.home] and handoff == ["armed"]
    assert "saved relay services: done" in output


def test_one_failure_does_not_hide_other_cleanup_and_keeps_recovery(
    machine, monkeypatch
):
    value, calls, handoff = machine

    def command(args):
        calls.append(args)
        if args[:2] == ["project", "uninstall"] and "--check" not in args:
            raise OSError("checkout is read-only")

    monkeypatch.setattr(steps, "command", command)
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert ["ui", "down"] in calls
    # The failed project's retry needs its server, so both stay.
    assert not any(args[:2] == ["self-host", "teardown"] for args in calls)
    assert ["local-postgres", "stop"] not in calls
    kept = "kept: a project step failed and its retry needs this server"
    assert f"local Postgres: skipped ({kept})" in output
    assert f"self-host {value.bundles[0][0]}: skipped ({kept})" in output
    assert value.config.is_file()
    assert not handoff
    assert any("project" in line and "failed" in line for line in output)
    assert any("CLI: skipped" in line for line in output)


def test_project_preflight_refusal_stops_before_anything_changes(
    machine, monkeypatch
):
    value, calls, handoff = machine

    def command(args):
        calls.append(args)
        if "--check" in args:
            raise UninstallError("project_uninstall_lane_dirty: lane holds work")

    monkeypatch.setattr(steps, "command", command)
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert len(calls) == 1 and "--check" in calls[0] and not handoff
    assert value.home.exists()
    assert f"project {value.projects[0]}: refused (project_uninstall_lane_dirty: lane holds work)" in output
    assert "remaining steps: skipped (a project would refuse uninstall; nothing else changed)" in output


def test_cli_spawn_failure_keeps_machine_home(machine, monkeypatch):
    value, _, _ = machine
    monkeypatch.setattr(
        steps.machine_uninstall_detached,
        "prepare",
        lambda home: steps._fail("spawn refused"),
    )
    assert steps.remove(value, (), lambda line: None) == 1
    assert value.config.is_file()


def test_docker_discovery_failure_keeps_recovery_state(machine):
    value, calls, handoff = machine
    value = replace(
        value,
        bundles=(),
        discovery_error="uninstall_docker_inventory_failed: start Docker",
    )
    assert steps.remove(value, (), lambda line: None) == 1
    assert value.config.is_file()
    assert ["ui", "down"] in calls
    assert not handoff


@pytest.mark.windows
def test_windows_reports_wsl_hosted_server_and_still_completes(machine):
    value, calls, handoff = machine
    value = replace(value, bundles=(), wsl_bundles=("/home/ada/yoke-server",))
    output = []
    assert steps.remove(value, (), output.append) == 0
    assert not any(args[:2] == ["self-host", "teardown"] for args in calls)
    assert (
        "self-host /home/ada/yoke-server: skipped (hosted in WSL; tear it down "
        "from WSL with `yoke self-host teardown --dir /home/ada/yoke-server`)"
    ) in output
    assert not any(line.startswith("self-host: skipped") for line in output)
    assert not value.home.exists()
    assert handoff == ["armed"]


@pytest.mark.windows
def test_home_removal_uses_the_platform_tree_remover(machine, monkeypatch):
    value, _calls, handoff = machine
    removed = []
    monkeypatch.setattr(steps, "remove_tree", removed.append)
    assert steps.remove(value, value.projects, lambda line: None) == 0
    assert removed == [value.home]
    assert handoff == ["armed"]


@pytest.mark.windows
def test_locked_home_file_keeps_cli_for_recovery(machine, monkeypatch):
    value, _calls, handoff = machine

    def locked(path):
        raise OSError(
            f"remove_tree_locked: {path / 'yoke.db'} is open in another process"
        )

    monkeypatch.setattr(steps, "remove_tree", locked)
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert handoff == ["cancelled"]
    assert any("machine home: failed" in line and "yoke.db" in line for line in output)
    assert "CLI: skipped (machine home removal failed)" in output


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"connections": {}},
        {"github": {"api_url": "https://api.github.com"}, "connections": {}},
    ],
)
def test_half_setup_skips_github_and_completes_removal(machine, payload):
    value, calls, handoff = machine
    value.config.write_text(json.dumps(payload))
    value = replace(value, projects=(), relay_envs=(), local_universe=False, bundles=())
    output = []
    assert steps.remove(value, (), output.append) == 0
    assert not any(args[:2] == ["github", "disconnect"] for args in calls)
    assert any(line.startswith("GitHub: skipped (") for line in output)
    assert not value.home.exists()
    assert handoff == ["armed"]


def test_machine_hooks_and_recorded_settings_are_removed_before_home(machine, tmp_path):
    value, _, _ = machine
    cursor_home = tmp_path / "harness-home" / ".cursor"  # the conftest-isolated home
    cursor_home.mkdir(parents=True)
    ensure_machine_hooks(["cursor"])
    hooks = cursor_home / "hooks.json"
    assert hooks.is_file()
    settings = tmp_path / "cli-config.json"
    settings.write_text('{"model": "x", "approvalMode": "unrestricted"}')
    ledger.record(
        ledger.json_entry(settings, ["approvalMode"], "unrestricted", existing_depth=0)
    )
    output = []
    assert steps.remove(value, value.projects, output.append) == 0
    assert not hooks.exists()
    assert json.loads(settings.read_text()) == {"model": "x"}
    created = f"cursor: deleted {hooks} (Yoke created it"
    assert any(x.startswith("machine-wide hooks: ") and created in x for x in output)
    assert "machine-wide hooks: done" in output
    assert "harness settings: done" in output
    assert not value.home.exists()


def test_unrevertable_setting_fails_and_keeps_home(machine, tmp_path):
    value, _, handoff = machine
    broken = tmp_path / "cli-config.json"
    broken.write_text("{not json")
    ledger.record(
        ledger.json_entry(broken, ["approvalMode"], "unrestricted", existing_depth=0)
    )
    output = []
    assert steps.remove(value, value.projects, output.append) == 1
    assert any("uninstall_harness_settings_failed" in line for line in output)
    assert value.config.is_file() and not handoff


def test_no_record_skips_harness_settings(machine):
    value, _, _ = machine
    output = []
    steps.remove(value, value.projects, output.append)
    assert "harness settings: skipped (none recorded as written by Yoke)" in output


def test_configured_github_uses_existing_disconnect(machine):
    value, calls, _ = machine
    value.config.write_text(
        json.dumps(
            {
                "github": {"api_url": "https://api.github.com"},
                "active_env": "remote",
                "connections": {"remote": {"transport": "https"}},
            }
        )
    )
    assert steps.remove(value, (), lambda _: None) == 0
    assert ["github", "disconnect", "--config", str(value.config)] in calls


@pytest.mark.parametrize("returncode", [0, 1])
def test_project_uninstall_reasons_reach_aggregate_output(
    monkeypatch, capsys, returncode
):
    report = {"outcome": "partial", "warnings": ["project_uninstall_why: fix it"]}
    monkeypatch.setattr(
        steps.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=returncode, stdout=json.dumps(report), stderr=""
        ),
    )
    args = ["project", "uninstall", "/checkout", "--json"]
    if returncode:
        with pytest.raises(UninstallError, match="project_uninstall_why: fix it"):
            steps.command(args)
    else:
        steps.command(args)
        assert "project uninstall: project_uninstall_why: fix it" in (
            capsys.readouterr().out
        )
