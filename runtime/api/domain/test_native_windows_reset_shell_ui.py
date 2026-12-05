"""Reset clears Windows shell UI that holds the test user's foreground."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from yoke_harness.native_windows import shell_ui

pytestmark = pytest.mark.windows

HOME = r"C:\Users\yokeqa"


def _control(monkeypatch, outcome):
    seen = {}

    def desktop(control, script, *, timeout=60, hidden=False):
        seen.update(script=script, hidden=hidden, timeout=timeout)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr("yoke_harness.native_windows.desktop.desktop_script", desktop)
    return SimpleNamespace(home=HOME), seen


def test_dismissal_runs_hidden_in_the_desktop_session_and_records_what_it_stopped(monkeypatch):
    receipt = {
        "foreground": "StartMenuExperienceHost",
        "stopped": [{"process": "StartMenuExperienceHost", "id": 4242, "restarted": True}],
    }
    control, seen = _control(monkeypatch, subprocess.CompletedProcess(
        [], 0, "noise\n" + shell_ui.RECEIPT + json.dumps(receipt) + "\n", ""
    ))
    result = shell_ui.dismiss_shell_ui(control)
    assert result.ok and result.error_code is None
    assert result.evidence == {"shell_ui": receipt}
    # A visible task window would take the foreground the check reads.
    assert seen["hidden"] is True
    for name in ("StartMenuExperienceHost", "SearchHost", "ShellExperienceHost"):
        assert f"'{name}'" in seen["script"]
    assert "GetForegroundWindow" in seen["script"]
    # Escape would reach whatever window Windows focuses next.
    assert "SendKeys" not in seen["script"] and "{ESC}" not in seen["script"]


def test_a_shell_host_in_the_foreground_stops_every_shell_host_in_the_session():
    # One host can own the foreground while another draws the open Start menu.
    assert "Get-Process -Name $shellUi" in shell_ui.DISMISS
    assert "foreground_after=" in shell_ui.DISMISS


@pytest.mark.parametrize("outcome", [
    subprocess.CompletedProcess([], 1, "", "Access is denied"),
    subprocess.CompletedProcess([], 0, "no receipt", ""),
    RuntimeError("interactive task did not start"),
])
def test_a_dismissal_that_cannot_answer_fails_reset_with_its_recovery(monkeypatch, outcome):
    control, _ = _control(monkeypatch, outcome)
    result = shell_ui.dismiss_shell_ui(control)
    assert not result.ok
    assert result.error_code == "windows_reset_shell_ui_dismiss_failed"
    assert "yoke test-machine reset" in result.evidence["recovery"]
    assert result.evidence["diagnostic"]


def _run_fixture(tmp_path, foreground, restarts, others=()):
    # Id 10 owns the foreground; each other (name, session) gets the next id.
    rows = [(foreground, 1), ("explorer", 1), *others]
    entries = ",\n".join(
        f" [pscustomobject]@{{Id={10 + i};ProcessName='{name}';SessionId={session}}}"
        for i, (name, session) in enumerate(rows)
    )
    fixture = f"$restarts=${'true' if restarts else 'false'}\n$script:entries=@(\n{entries}\n)\n" + r"""
$script:stops=@()
function Get-YokeForegroundProcessId {10}
function Get-Process([int]$Id,[string[]]$Name,$ErrorAction){
 if($Id -eq $PID){return [pscustomobject]@{SessionId=1}}
 if($Id){return $script:entries | Where-Object Id -eq $Id}
 $script:entries | Where-Object {$Name -contains $_.ProcessName}
}
function Stop-Process([int]$Id,[switch]$Force,$ErrorAction){
 $script:stops+=$Id
 $stopped=$script:entries | Where-Object Id -eq $Id
 $script:entries=@($script:entries | Where-Object Id -ne $Id)
 if($restarts){$script:entries+=[pscustomobject]@{Id=$Id+100;ProcessName=$stopped.ProcessName;SessionId=1}}
}
"""
    script_file = tmp_path / "shell-ui.ps1"
    script_file.write_text(
        "$ErrorActionPreference='Stop'\n" + shell_ui.SELECTION + fixture
        + shell_ui.DISMISS.replace("AddSeconds(15)", "AddSeconds(1)")
        + "\nWrite-Output ('FIXTURE_STOPS '+(ConvertTo-Json -Compress -InputObject @($script:stops)))",
        encoding="utf-8-sig",
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script_file)],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    records = {
        marker: json.loads(line[len(marker):])
        for line in result.stdout.splitlines()
        for marker in ("FIXTURE_STOPS ", shell_ui.RECEIPT)
        if line.startswith(marker)
    }
    return records["FIXTURE_STOPS "], records[shell_ui.RECEIPT]


@pytest.mark.windows_only(reason="requires Windows PowerShell")
@pytest.mark.parametrize("restarts", [True, False])
def test_foreground_start_menu_is_stopped_and_its_restart_recorded(tmp_path, restarts):
    stops, receipt = _run_fixture(tmp_path, "StartMenuExperienceHost", restarts)
    assert stops == [10]
    assert receipt == {
        "foreground": "StartMenuExperienceHost",
        "stopped": [{"process": "StartMenuExperienceHost", "id": 10, "restarted": restarts}],
        "foreground_after": "",
    }


@pytest.mark.windows_only(reason="requires Windows PowerShell")
def test_start_search_in_the_foreground_also_stops_the_start_menu_host(tmp_path):
    # Windows 11 hosts the open Start menu's search box in SearchHost, so the
    # foreground host is not the one drawing the menu.
    stops, receipt = _run_fixture(
        tmp_path, "SearchHost", True,
        others=[("StartMenuExperienceHost", 1), ("ShellExperienceHost", 2)],
    )
    assert stops == [10, 12]
    assert receipt == {
        "foreground": "SearchHost",
        "stopped": [
            {"process": "SearchHost", "id": 10, "restarted": True},
            {"process": "StartMenuExperienceHost", "id": 12, "restarted": True},
        ],
        "foreground_after": "",
    }


@pytest.mark.windows_only(reason="requires Windows PowerShell")
def test_an_ordinary_foreground_app_is_left_running(tmp_path):
    stops, receipt = _run_fixture(tmp_path, "Codex", True, others=[("StartMenuExperienceHost", 1)])
    assert stops == []
    assert receipt == {"foreground": "Codex", "stopped": [], "foreground_after": "Codex"}


def test_reset_surfaces_a_console_refusal_from_the_bridge_check(monkeypatch):
    from yoke_contracts.test_machine_types import HostActionResult
    from yoke_harness import ssh_native_windows_host_operations as ops

    ready = HostActionResult(True, {})
    for name in ("retire_reset_identity", "profile_operation", "probe_console", "dismiss_shell_ui"):
        monkeypatch.setattr(ops, name, lambda *_, **__: ready)
    stale = HostActionResult(
        False, {"diagnostic": "task v1", "recovery": "re-provision this lab"}, "windows_console_task_stale"
    )
    lab = SimpleNamespace(golden_baseline_path=r"C:\YokeQa\goldens\baseline", check_terminal_bridge=lambda: stale)
    result = ops.SshNativeWindowsHostOperations.reset_installer_test_host(lab)
    assert not result.ok and result.error_code == "windows_console_task_stale"
    assert result.evidence["recovery"] == "re-provision this lab"
