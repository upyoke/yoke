"""Native Windows returns the lab account to the console after a viewer closes."""

from __future__ import annotations

import base64
import re
import subprocess

from yoke_contracts.test_machine_types import HostActionResult
from yoke_harness.native_windows import console, console_setup, desktop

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
    # WTSConnectState (info 8) must be WTSDisconnected (4); an Active viewer session is skipped.
    assert "$disconnected=@($owned | Where-Object { [YokeConsole]::Query($_,8) -eq 4 })" in program
    assert "if (!$disconnected.Count) { exit 0 }" in program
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
