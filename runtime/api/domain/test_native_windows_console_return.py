"""Native Windows returns the lab account to the console after a viewer closes."""

from __future__ import annotations

import base64
import json
import re
import subprocess

import pytest

from yoke_contracts.test_machine_types import HostActionResult
from yoke_harness.native_windows import console, console_setup, console_status, desktop

ACTIVE = HostActionResult(True, {"desktop_session": "windows_console"})
DISCONNECTED = HostActionResult(
    False,
    {"diagnostic": "windows_console_session_missing: lab session 1", "recovery": console.RECOVERY},
    "windows_console_not_ready",
)


def test_return_task_triggers_on_console_and_remote_disconnect():
    script = console_setup.console_settings_script()
    assert re.search(r"foreach \(\$change in 2,4\)", script)
    assert "$trigger.StateChange=$change" in script
    assert "$trigger.Delay='PT2S'" in script
    assert "StateChange=4" not in script


def test_return_script_moves_only_a_disconnected_session():
    script = console_setup.console_settings_script()
    [encoded] = re.findall(r"FromBase64String\('([^']+)'\)", script)
    program = base64.b64decode(encoded).decode()
    assert program == console_setup.RETURN_TO_CONSOLE
    assert "TASK_VERSION" not in program and "STATUS_PATH" not in program
    # WTSConnectState (info 8) must be WTSDisconnected (4); an Active viewer session is skipped.
    assert "$disconnected=@($owned | Where-Object { [YokeConsole]::Query($_,8) -eq 4 })" in program
    assert "if (!$disconnected.Count) { return 'no_disconnected_session' }" in program
    [tscon] = [line for line in program.splitlines() if "tscon.exe" in line]
    assert "$disconnected[0] /dest:console" in tscon


def test_console_wait_returns_once_the_console_is_back(monkeypatch):
    results = iter([DISCONNECTED, ACTIVE])
    sleeps = []
    monkeypatch.setattr(console, "probe_console", lambda control: next(results))
    result = console.await_console_return(object(), sleep=sleeps.append, clock=lambda: 0)
    assert result.ok and sleeps == [console.RETURN_POLL_SECONDS]


def test_console_wait_refuses_once_its_deadline_passes(monkeypatch):
    probes = []
    ticks = iter(range(0, 100, console.RETURN_POLL_SECONDS))
    monkeypatch.setattr(console, "probe_console", lambda control: probes.append(1) or DISCONNECTED)
    result = console.await_console_return(object(), sleep=lambda s: None, clock=lambda: next(ticks))
    assert result.error_code == "windows_console_not_ready"
    assert "tscon SESSION /dest:console" in result.evidence["recovery"]
    assert len(probes) == console.RETURN_WAIT_SECONDS // console.RETURN_POLL_SECONDS


def test_console_probe_names_the_tscon_return_for_the_disconnected_session():
    assert "tscon $session /dest:console" in console.PROBE
    assert "windows_console_session_missing: lab session $session is not on the console" in console.PROBE


class Control:
    home = r"C:\Users\yokeqa"

    def _run(self, script, **kw):
        return subprocess.CompletedProcess([], 0, "", "")


def test_failed_capture_on_a_disconnected_session_names_the_console(monkeypatch):
    monkeypatch.setattr(
        desktop, "desktop_script",
        lambda *a, **kw: subprocess.CompletedProcess([], 1, "", "The handle is invalid"),
    )
    monkeypatch.setattr(console, "probe_console", lambda control: DISCONNECTED)
    result = desktop.capture_desktop(Control())
    assert result.error_code == "windows_console_not_ready"
    assert result.evidence["capture_failure"] == "windows_desktop_capture_failed"
    assert "tscon" in result.evidence["recovery"]


def test_failed_capture_on_a_ready_console_keeps_the_capture_failure(monkeypatch):
    monkeypatch.setattr(
        desktop, "desktop_script",
        lambda *a, **kw: subprocess.CompletedProcess([], 1, "", "disk full"),
    )
    monkeypatch.setattr(console, "probe_console", lambda control: ACTIVE)
    result = desktop.capture_desktop(Control())
    assert result.error_code == "windows_desktop_capture_failed"
    assert result.evidence == {"recovery": "disk full"}


def test_successful_capture_never_probes_the_console(monkeypatch):
    monkeypatch.setattr(desktop, "desktop_script", lambda *a, **kw: subprocess.CompletedProcess([], 0, "", ""))
    monkeypatch.setattr(desktop, "screenshot_png", lambda data: (b"png", (1920, 1080)))
    monkeypatch.setattr(console, "probe_console", lambda control: (_ for _ in ()).throw(AssertionError("probed")))
    assert desktop.capture_desktop(Control()).ok


def _program():
    [encoded] = re.findall(
        r"FromBase64String\('([^']+)'\)", console_setup.console_settings_script())
    return base64.b64decode(encoded).decode()


def test_task_records_its_start_before_add_type_and_its_result_in_finally():
    program = _program()
    started = program.index("[ordered]@{version=2;started=")
    assert started < program.index("Write-YokeConsoleStatus $record") < program.index("Add-Type")
    _, after = program.split("} finally {")
    for field in ("tscon_exit_code", "session_state", "ended"):
        assert f"$record.{field}=" in after
    assert "Write-YokeConsoleStatus $record" in after
    assert "exit 0" not in program and "$record.outcome=" in program
    assert "$tscon=$LASTEXITCODE" in program


def test_every_status_write_replaces_the_record_from_the_same_folder():
    writer = console_setup.STATUS_WRITER
    refuse = writer.index("windows_console_status_path_invalid")
    assert "$existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)" in writer
    assert refuse < writer.index("Move-Item")
    assert "Join-Path 'C:\\ProgramData\\YokeQaConsole' ('status-'" in writer
    assert "Move-Item -LiteralPath $temp -Destination 'C:\\ProgramData\\YokeQaConsole\\status.json' -Force" in writer
    assert writer in _program()


def test_provisioning_locks_the_status_folder_and_records_the_registration():
    script = console_setup.console_settings_script()
    assert "function Assert-YokePrivateObject" not in script  # the caller defines it
    assert "$statusRoot='C:\\ProgramData\\YokeQaConsole'" in script
    # The folder never exists with ProgramData's inherited Users rights.
    created = script.index("$null=[IO.Directory]::CreateDirectory($statusRoot,$created)")
    assert script.index("$created.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))") < created
    assert "New-Item -ItemType Directory -Path $statusRoot" not in script
    assert "$acl.SetAccessRuleProtection($true,$false)" in script
    # The access-only ACL must not carry an owner, or it would undo SYSTEM ownership.
    assert "$statusAcl.SetOwner" not in script
    assert "Assert-YokePrivateObject $statusRoot $true" in script
    assert "/setowner '*S-1-5-18'" in script
    children = script.index("Get-ChildItem -LiteralPath $statusRoot -Force")
    assert script.index("windows_console_status_acl_failed") < children
    assert "Assert-YokePrivateObject $child.FullName $false" in script
    assert "$grants=[ordered]@{'S-1-5-18'='FullControl';'S-1-5-32-544'='FullControl';$sid='ReadAndExecute'}" in script
    assert "$definition.Settings.ExecutionTimeLimit='PT2M'" in script
    registered = script.index("Write-YokeConsoleStatus ([ordered]@{version=2;registered=")
    assert script.index("RegisterTaskDefinition(") < registered


@pytest.mark.parametrize(
    "record, current, summary",
    [
        ({"version": 2, "registered": "T0"}, True, "console-return task v2: registered at T0; it has not run since"),
        ({"version": 2, "started": "T0"}, True,
         "console-return task v2: last run started at T0 and never finished: Task Scheduler terminated it"),
        ({"version": 2, "started": "T0", "ended": "T1", "outcome": "returned", "tscon_exit_code": 0,
          "session_state": "session 2 Active on console"}, True,
         "console-return task v2: last run T0 to T1: returned; tscon exit 0; lab session after: session 2 Active on console"),
        ({"version": 1, "registered": "T0"}, False,
         "console-return task missing or stale: re-provision this lab (status version 1, expected 2)"),
        ("not json", False, "console-return task missing or stale: re-provision this lab (status.json is not a status record)"),
    ],
)
def test_status_record_describes_the_last_run(record, current, summary):
    text = record if isinstance(record, str) else json.dumps(record)
    assert console_status.describe(text) == console_status.ConsoleTaskStatus(current, summary)


def test_unreadable_status_is_a_read_error_not_a_stale_task(monkeypatch):
    control = Control()
    control._run = lambda script, **kw: subprocess.CompletedProcess([], 255, "", "Connection reset")
    status = console_status.read_task_status(control)
    assert not status.current and status.read_failed
    assert status.summary == "console-return task status could not be read over SSH (exit 255): Connection reset"
    monkeypatch.setattr(console, "probe_console", lambda control, wsl: ACTIVE)
    result = console.verify_console(control, lambda: HostActionResult(True, {}))
    assert result.error_code == "windows_console_task_status_unreadable"
    assert result.evidence == {"diagnostic": status.summary, "recovery": console_status.READ_RECOVERY}


@pytest.mark.parametrize("wsl", [False, True])
@pytest.mark.parametrize("ready", [False, True])
def test_interactive_windows_console_probe_requires_receipt(monkeypatch, wsl, ready):
    control = object()

    def task(host, script, *, timeout):
        assert host is control and timeout == 30
        assert "Get-Process explorer" in script
        assert "InputDesktopReady()" in script
        assert ("wsl.exe" in script) is wsl
        resolution = "" if wsl else "1920x1080\n"
        return subprocess.CompletedProcess([], 0, resolution + console.RECEIPT if ready else "", "")

    monkeypatch.setattr(console.desktop, "desktop_script", task)
    result = console.probe_console(control, wsl=wsl)
    assert result.ok is ready
    if ready:
        assert result.evidence == {
            "desktop_session": "windows_console", "wsl_started": wsl,
            **({} if wsl else {"resolution": "1920x1080"}),
        }
    else:
        assert result.error_code == "windows_console_not_ready"
        assert "the next lease cold-boots and autologon signs in" in result.evidence["recovery"]


def test_native_provisioning_defines_the_private_guard_before_the_status_folder(monkeypatch):
    from yoke_contracts.machine_fixture_verify import VERIFY_MARKER
    from yoke_harness.native_windows import provision

    scripts = []
    monkeypatch.setattr(provision, "test_machine_secret_path", lambda *a: "key")
    monkeypatch.setattr(provision, "read_test_machine_secret", lambda *a: "secret")
    monkeypatch.setattr(provision.subprocess, "run",
                        lambda argv, **kw: subprocess.CompletedProcess(argv, 0, "ssh-ed25519 KEY", ""))

    def admin(key, host, user, script, **kwargs):
        scripts.append(script)
        out = (VERIFY_MARKER + '{"fixture":"second-user","operation":"setup","ok":true}'
               if "fixture='second-user';operation='setup'" in script
               else "Native OpenSSH ready; password authentication disabled.")
        return subprocess.CompletedProcess([], 0, out, "")

    monkeypatch.setattr(provision, "admin_script", admin)
    provision.provision("project", "machine", "host", "group", "admin", "qa", bootstrap_transport="ssh")
    [setup] = [script for script in scripts if "RegisterTaskDefinition" in script]
    assert setup.index("function Assert-YokePrivateObject") < setup.index("Assert-YokePrivateObject $statusRoot")
