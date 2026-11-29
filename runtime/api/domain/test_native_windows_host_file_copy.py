"""Native Windows host-copy names each refusal with its reason and recovery.

Path guards run before any connection, and a bare executable that cannot start
is a named refusal. On Windows the real PowerShell reader runs on this machine
in place of SSH, so the checks cover the script a Test Machine runs. Report
validation and the handshake are covered with stubbed reports in
test_native_windows_copy_report.py.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain import agent_mission_host_copy_cli
from yoke_harness.native_windows import file_copy
from yoke_harness.native_windows.stdin_frame import frame_bytes
from yoke_harness.native_windows.transport import WindowsTransport
from yoke_harness.remote_file_copy import HostCopyRefused

SCRATCH = r"C:\Users\yokeqa\AppData\Local\Temp\yoke-qa-mission"
LOG = r"C:\Users\yokeqa\AppData\Roaming\Cursor\logs\20261128\cursor.hooks.log"
PAYLOAD = bytes(range(256))[::-1] * 400 + b"\xff\xfe\x00\x80"


def _transport(ssh_argv) -> WindowsTransport:
    transport = WindowsTransport.__new__(WindowsTransport)
    transport.secret_values = ("private-secret",)
    transport._ssh_argv = ssh_argv
    return transport


def _copy(transport, source, destination, *, max_bytes=1024 * 1024) -> int:
    return transport.copy_file_to(
        source, destination, max_bytes=max_bytes, refused_root=SCRATCH
    )


def _refused(transport, source, destination, **kwargs) -> HostCopyRefused:
    with pytest.raises(HostCopyRefused) as caught:
        _copy(transport, source, destination, **kwargs)
    assert "Recovery: " in str(caught.value)
    return caught.value


def test_path_guards_refuse_before_connecting(tmp_path):
    def no_connection(script):
        raise AssertionError("a refused path must not reach the host")

    transport = _transport(no_connection)
    cases = {
        r"Users\yokeqa\shot.png": "host_copy_path_not_absolute",
        r"C:shot.png": "host_copy_path_not_absolute",
        SCRATCH: "host_copy_path_in_mission_scratch",
        SCRATCH.upper() + r"\token": "host_copy_path_in_mission_scratch",
        SCRATCH + r"\..\yoke-qa-mission\absent": "host_copy_path_in_mission_scratch",
    }
    for source, code in cases.items():
        assert _refused(transport, source, tmp_path / "out.bin").code == code
    assert list(tmp_path.iterdir()) == []


def test_unstartable_executable_is_a_named_refusal():
    from yoke_harness.native_windows.transport import process_script

    script = process_script(["yoke", "--version"])
    assert "windows_process_start_failed: yoke did not start" in script
    assert "Recovery: Pass the executable by its full path" in script
    # Only a failed start is caught: the child's own exit status passes through.
    assert "$code=$p.ExitCode; $p.Dispose(); exit $code" in script
    assert script.index("exit 127") < script.index("$p.WaitForExit()")


def test_cli_prints_a_local_host_error_with_its_recovery(monkeypatch, capsys):
    def refuse(contract, *, source, destination):
        raise HostControlLocalError(
            code="native_windows_test_user_required",
            phase="host_facts_ssh",
            detail="this token is an administrator",
            recovery_hint="Run `yoke test-machine reset`, then retry.",
        )

    monkeypatch.setattr(
        agent_mission_host_copy_cli,
        "resolve_mission_contract",
        lambda parsed, prog: {"operation": "plan_case"},
    )
    monkeypatch.setattr(
        agent_mission_host_copy_cli, "execute_agent_mission_host_copy", refuse
    )
    code = agent_mission_host_copy_cli.run(
        ["--item", "YOK-42", "--execution-id", "exec-1", "--requirement-id", "9",
         "--from", LOG, "--to", "local.log"]
    )
    err = capsys.readouterr().err
    assert code == 2
    assert "native_windows_test_user_required" in err
    assert "yoke test-machine reset" in err
    assert "ValueError" not in err


def _powershell_transport() -> WindowsTransport:
    transport = WindowsTransport.__new__(WindowsTransport)
    transport.secret_values = ()
    transport.admin_refusal = None
    transport.connection_prefix = lambda: []
    # The real wrapper's command line, run locally as argv in place of SSH.
    transport._ssh_argv = lambda script: WindowsTransport._ssh_argv(transport, script)[-1].split()
    return transport


def _raw_reader(transport, path, *, max_bytes):
    """Run the real reader once and return its raw stdout and stderr."""
    frame = frame_bytes(file_copy.reader_script(path, SCRATCH, max_bytes).encode())
    completed = subprocess.run(
        transport._ssh_argv(file_copy.BOOTSTRAP), input=frame.encode("ascii"),
        capture_output=True, timeout=120,
    )
    return completed.stdout.decode("ascii"), completed.stderr.decode("utf-8", "replace")


@pytest.mark.windows
@pytest.mark.windows_only(reason="runs the PowerShell reader with powershell.exe")
def test_powershell_reader_copies_and_refuses_on_windows(tmp_path):
    import ctypes

    host = tmp_path / "host"
    host.mkdir()
    source = host / "app.log"
    source.write_bytes(PAYLOAD)
    destination = tmp_path / "copy.log"
    transport = _powershell_transport()
    # A writer that still holds the log open, as an app writing its log does.
    with source.open("ab"):
        assert _copy(transport, str(source), destination) == len(PAYLOAD)
    assert destination.read_bytes() == PAYLOAD

    # The reader and the controller agree on case: an upper-cased path copies.
    assert _copy(transport, str(source).upper(), destination) == len(PAYLOAD)
    assert _refused(transport, str(host / "absent.log"), destination).code == (
        "host_copy_file_missing"
    )
    assert _refused(transport, str(host), destination).code == "host_copy_not_a_file"
    assert _refused(transport, str(source), destination, max_bytes=10).code == (
        "host_copy_file_too_large"
    )
    # The reader itself refuses: it writes its report and not one payload byte.
    stdout, stderr = _raw_reader(transport, str(source), max_bytes=10)
    report, *rest = stdout.splitlines()
    assert json.loads(report)["allowed"] is False and rest == []
    assert "reader stage: refused (too large)" in stderr
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(source), 0x40000000, 0, None, 3, 0, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    try:
        assert _refused(transport, str(source), destination).code == (
            "host_copy_file_locked"
        )
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    junction = tmp_path / "junction"
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(junction), str(host)],
        check=True, capture_output=True,
    )
    linked = _refused(transport, str(junction / "app.log"), destination)
    assert linked.code == "host_copy_path_has_link"
    assert destination.read_bytes() == PAYLOAD
