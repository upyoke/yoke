"""Native host boundaries and recovery, exercised without a Windows controller."""

import base64
import json
import subprocess
from types import SimpleNamespace

import pytest

from yoke_contracts.machine_config.test_machine import validate_golden_baseline_path
from yoke_harness.native_windows.baseline import golden_path, profile_operation
from yoke_harness.native_windows.desktop import desktop_script
from yoke_harness.native_windows.transport import WindowsTransport, command


pytestmark = pytest.mark.windows


def completed(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def test_powershell_arguments_remain_literal():
    assert command(["app.exe", "a'b; $(evil)", ""]) == "& 'app.exe' 'a''b; $(evil)' ''"
    control = object.__new__(WindowsTransport)
    control._key_path = "key"
    control._host = "host"
    control._user = "test"
    control._control_path = "socket"
    argv = control._ssh_argv('Write-Output "héllo"')
    script = base64.b64decode(argv[-1].split()[-1]).decode("utf-16-le")
    assert 'Write-Output "héllo"' in script
    assert "wsl" not in argv[-1]
    assert "catch" in script


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\qa",
        r"C:\Users\qa\golden",
        r"C:\Users",
        r"C:\goldens\..\qa",
        "relative",
    ],
)
def test_golden_cannot_clear_or_live_inside_profile(path):
    with pytest.raises(ValueError, match="windows_golden_path_unsafe"):
        golden_path(SimpleNamespace(home=r"C:\Users\qa"), path)


def test_windows_golden_contract_is_controller_independent():
    path = r"C:\YokeQa\goldens\baseline"
    assert validate_golden_baseline_path(path) == path
    assert golden_path(SimpleNamespace(home=r"C:\Users\qa"), path) == path


def test_profile_copy_failure_does_not_report_restored():
    scripts = []

    def run(script, **kwargs):
        if "Get-YokeProfileProcesses).Count" in script:
            return completed(returncode=0, stdout="YOKE_RESET_PROCESS_DISCOVERY empty")
        scripts.append(script)
        return completed(returncode=1, stderr="locked profile: close app and retry")

    result = profile_operation(
        SimpleNamespace(home=r"C:\Users\qa", _run=run),
        "reset",
        r"C:\YokeQa\goldens\baseline",
    )
    assert not result.ok
    assert result.error_code == "windows_profile_reset_failed"
    assert len(scripts) == 1
    assert "robocopy.exe" in scripts[0]
    assert "Restore-YokeUserPath $pathKey $state.user_path_snapshot" in scripts[0]
    assert "Remove-YokeTask $task.Path" in scripts[0]
    assert "AppData\\Roaming\\Claude" in scripts[0]
    assert not any(line.startswith("+") for line in scripts[0].splitlines())


@pytest.mark.parametrize("hidden", [False, True])
def test_desktop_task_uses_interactive_user_and_is_cleaned(hidden):
    scripts = []
    uploads = []
    control = SimpleNamespace(
        home=r"C:\Users\qa",
        upload_remote_text=lambda path, text: uploads.append((path, text)),
        read_remote_text=lambda path: json.dumps(
            {"exit_code": 7, "stdout": "native", "stderr": "expected"}
        ),
    )
    control._run = lambda script, **kwargs: scripts.append(script) or completed()
    result = desktop_script(control, "exit 7", timeout=1, hidden=hidden)
    assert result.returncode == 7
    assert result.stdout == "native"
    # The console user's interactive token (3), never S4U or a stored password.
    assert "Principal.LogonType=$logonType" in scripts[0]
    assert scripts[0].rstrip().endswith(" 21 3; $task.Run($null) | Out-Null")
    assert "Principal.RunLevel=0" in scripts[0]
    assert "Remove-YokeTask 'YokeQa-" in scripts[-1]
    path, args = ("conhost.exe", "'--headless powershell.exe -NoLogo -NoProfile -File ") if hidden else ("powershell.exe", "'-NoLogo -NoProfile -WindowStyle Normal -File ")
    assert f"'{path}' {args}" in scripts[0] and f"Path -ne '{path}' -or" in scripts[-1] and f"Arguments -ne {args}" in scripts[-1] and ("-WindowStyle" in scripts[0]) is not hidden
    assert uploads[0][1] == "exit 7"


def test_desktop_child_stderr_cannot_abort_a_successful_command():
    uploads = []
    control = SimpleNamespace(
        home=r"C:\Users\qa",
        upload_remote_text=lambda path, text: uploads.append((path, text)),
        read_remote_text=lambda path: json.dumps(
            {"exit_code": 0, "stdout": "{}\n", "stderr": "Waiting by design\n"}
        ),
    )
    control._run = lambda script, **kwargs: completed()
    desktop_script(control, "yoke qa browser setup", timeout=1)
    wrapper = uploads[1][1]
    call, rest = wrapper.split("& powershell.exe", 1)
    # PowerShell 5.1 raises on a native stderr line under 'Stop'.
    assert call.rstrip().endswith("$ErrorActionPreference='Continue'\n  $lines = @(")
    assert " 2>&1)" in rest.splitlines()[0] and " 2> " not in wrapper
    assert "[Management.Automation.ErrorRecord]" in rest


def test_native_refresh_never_runs_posix_python(monkeypatch):
    from yoke_harness.golden_harness_clis import probe_harness_cli_versions

    seen = []

    def run(script, **kwargs):
        seen.append(script)
        return completed('{"codex":"1.2.3","claude-code":"2.3.4","cursor":"3.4.5"}')

    monkeypatch.setattr(
        "yoke_harness.native_windows.harness_clis.desktop_script",
        lambda control, script, **kwargs: run(script),
    )
    versions = probe_harness_cli_versions(SimpleNamespace(os="windows", _run=run))
    assert versions["codex"] == "1.2.3"
    assert "/usr/bin/python3" not in seen[0]
    assert "Get-Command" in seen[0]


def test_native_console_task_outlives_open_and_is_owned_until_close(monkeypatch):
    from yoke_harness.native_windows.terminal import WindowsTerminal

    calls = []
    control = SimpleNamespace(
        home=r"C:\Users\qa",
        upload_remote_text=lambda *args: None,
        read_remote_text=lambda path: "456",
        _run=lambda script, **kwargs: calls.append(script) or completed(),
    )
    terminal = WindowsTerminal(control)
    assert terminal.launch("Write-Host native")
    assert terminal.pid == 456
    assert not any("Remove-YokeTask '" in script for script in calls)
    assert terminal.close()
    assert any("Remove-YokeTask '" in script for script in calls)
    assert any("$task.Stop(0)" in script for script in calls)


def test_windows_probe_parser_accepts_native_executables_and_rejects_relative():
    from yoke_harness.ssh_mac_baseline_probes import parse_baseline_probes

    document = {
        "probes": [{"name": "native", "argv": [r"C:\Python\python.exe", "--version"]}]
    }
    assert (
        parse_baseline_probes(json.dumps(document))[0].argv[0]
        == r"C:\Python\python.exe"
    )
    document["probes"][0]["argv"][0] = r"Python\python.exe"
    with pytest.raises(ValueError, match="absolute program"):
        parse_baseline_probes(json.dumps(document))


def test_process_arguments_keep_empty_values_without_powershell_reparsing():
    from yoke_harness.native_windows.transport import process_script

    script = process_script(["app.exe", "", 'a"b', "x;y"])
    assert "$info.UseShellExecute=$false" in script
    assert subprocess.list2cmdline(["", 'a"b', "x;y"]).replace("'", "''") in script


def test_azure_script_error_with_exit_zero_is_a_refusal(monkeypatch):
    from yoke_harness.native_windows import provision

    replies = iter(
        [completed("ssh-ed25519 PUBLIC"), completed("ParserError: invalid script")]
    )
    monkeypatch.setattr(
        provision.subprocess, "run", lambda *args, **kwargs: next(replies)
    )
    monkeypatch.setattr(
        provision, "test_machine_secret_path", lambda *args: "private-key"
    )
    with pytest.raises(RuntimeError, match="windows_openssh_bootstrap_failed"):
        provision.provision("project", "machine", "host", "group", "admin", "test")


def test_registered_native_goldens_are_checked_with_powershell():
    from yoke_harness.registered_golden_check import check_registered_goldens

    scripts = []
    path = r"C:\YokeQa\goldens\baseline"
    registered = [{"test_machine": "machine", "path": path}]
    check_registered_goldens(
        lambda script, **kwargs: scripts.append(script) or completed(),
        registered,
        os_name="windows",
    )
    assert "Get-Item -LiteralPath" in scripts[0]
    assert path in scripts[0]
    assert "for path in" not in scripts[0]


def test_native_retention_preserves_other_registered_goldens():
    from yoke_harness.native_windows.retention import retain

    scripts = []
    replies = iter(
        [
            completed(json.dumps(["qa-home-old", "qa-home-kept", "qa-home-new"])),
            completed(),
        ]
    )
    control = SimpleNamespace(
        home=r"C:\Users\qa",
        _user="qa",
        _run=lambda script, **kwargs: scripts.append(script) or next(replies),
    )
    removed = retain(
        control,
        r"C:\YokeQa\goldens\qa-home-new",
        [r"C:\YokeQa\goldens\qa-home-new", r"C:\YokeQa\goldens\qa-home-kept"],
    )
    assert removed == ("qa-home-old",)
    assert "qa-home-kept" not in scripts[1]
    assert "qa-home-new" not in scripts[1]
    assert "Remove-Item -LiteralPath" in scripts[1]


def test_bootstrap_waits_for_an_existing_guest_command(monkeypatch):
    from yoke_harness.native_windows import provision

    sleeps = []
    replies = iter(
        [
            completed("ssh-ed25519 PUBLIC"),
            completed(
                returncode=1, stderr="Run command extension execution is in progress"
            ),
            completed("ParserError: diagnosed guest failure"),
        ]
    )
    monkeypatch.setattr(
        provision.subprocess, "run", lambda *args, **kwargs: next(replies)
    )
    monkeypatch.setattr(
        provision, "test_machine_secret_path", lambda *args: "private-key"
    )
    monkeypatch.setattr(provision.time, "sleep", lambda seconds: sleeps.append(seconds))
    with pytest.raises(RuntimeError, match="windows_openssh_bootstrap_failed"):
        provision.provision("project", "machine", "host", "group", "admin", "test")
    assert sleeps == [30]


def test_native_harness_requests_recognize_windows_launcher_paths():
    from yoke_harness.baseline_harness_requests import harness_request

    request = harness_request([r"C:\Users\qa\.local\bin\codex.cmd"])
    assert request.name == "Codex"
    assert request.argv[0].endswith("codex.cmd")


def test_provision_firewall_commands_cannot_prompt_or_hide_creation_errors(monkeypatch):
    from pathlib import Path
    from yoke_harness.native_windows import provision

    scripts = []

    def run(argv, **kwargs):
        if argv[0] == "ssh-keygen":
            return completed("ssh-ed25519 PUBLIC")
        wrapper = Path(argv[argv.index("--scripts") + 1][1:]).read_text()
        assert "-NoProfile -NonInteractive" in wrapper
        assert "if($LASTEXITCODE -ne 0){exit $LASTEXITCODE}" in wrapper
        payload = wrapper.split("-EncodedCommand ", 1)[1].splitlines()[0]
        scripts.append(base64.b64decode(payload).decode("utf-16le"))
        return completed("Native OpenSSH ready; password authentication disabled.")

    def admin_script(key, host, user, script, **kwargs):
        scripts.append(script)
        raise RuntimeError("test_setup_captured")

    monkeypatch.setattr(provision.subprocess, "run", run)
    monkeypatch.setattr(provision, "admin_script", admin_script)
    monkeypatch.setattr(provision, "test_machine_secret_path", lambda *a: "key")
    monkeypatch.setattr(
        provision, "read_test_machine_secret", lambda *a: "secret"
    )
    with pytest.raises(RuntimeError, match="test_setup_captured"):
        provision.provision("project", "machine", "host", "group", "admin", "test")
    assert len(scripts) == 2
    for script, name, port in [(scripts[0], "YokeQaSsh", 22)]:
        create = next(
            line
            for line in script.splitlines()
            if line.startswith("New-NetFirewallRule")
        )
        assert f"-Name {name} -DisplayName 'Yoke QA " in create
        assert "-ErrorAction Stop" in create
        assert "SilentlyContinue" not in create
        assert f"-LocalPort {port}" in create
        assert f"-PolicyStore ActiveStore -Name {name} -ErrorAction Stop" in script
        assert "Get-NetFirewallPortFilter -ErrorAction Stop" in script
        assert script.index("Remove-NetFirewallRule") < script.index(create)
    assert "New-NetFirewallRule" not in scripts[1]
    assert "-DefaultInboundAction Block" in scripts[1]
    assert "Get-NetFirewallServiceFilter -ErrorAction Stop" in scripts[1]
    stages = ["capability", "configuration", "firewall", "service"]
    positions = [scripts[0].index(f"Native OpenSSH stage: {stage}") for stage in stages]
    assert positions == sorted(positions)


@pytest.mark.parametrize("bridge_ok", [True, False])
def test_reset_clears_shell_ui_then_proves_the_terminal_bridge(monkeypatch, bridge_ok):
    from yoke_harness import ssh_native_windows_host_operations as ops
    from yoke_contracts.test_machine_types import HostActionResult as R

    calls, row = [], {"name": "input", "ok": False, "recovery": "close whatever holds keyboard focus"}

    def step(name, evidence=None):
        return lambda *_, **__: calls.append(name) or R(True, evidence or {})

    for name in ("retire_reset_identity", "profile_operation", "probe_console"):
        monkeypatch.setattr(ops, name, step(name))
    monkeypatch.setattr(ops, "dismiss_shell_ui", step("shell_ui", {"shell_ui": {"stopped": ["menu"]}}))
    bridge = R(True, {"checks": []}) if bridge_ok else R(False, {"checks": [row]}, "windows_terminal_input_failed")
    lab = SimpleNamespace(golden_baseline_path=r"C:\YokeQa\goldens\baseline", _run=lambda _: completed(),
                          check_terminal_bridge=lambda: calls.append("bridge") or bridge)
    result = ops.SshNativeWindowsHostOperations.reset_installer_test_host(lab)
    assert calls == ["retire_reset_identity", "profile_operation", "probe_console", "shell_ui", "bridge"]
    assert result.ok is bridge_ok and result.evidence["shell_ui"] == {"stopped": ["menu"]}
    assert result.evidence["terminal_bridge"] == bridge.evidence
    if not bridge_ok:
        assert result.error_code == "windows_terminal_input_failed" and result.evidence["recovery"] == row["recovery"]
