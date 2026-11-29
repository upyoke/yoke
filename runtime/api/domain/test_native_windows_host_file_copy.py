"""Native Windows host-copy names each refusal with its reason and recovery.

Path guards run before any connection. Reader exit codes map to the shared
``HostCopyRefused`` codes. On Windows the real PowerShell reader runs on this
machine in place of SSH, so the checks cover the script a Test Machine runs.
"""

from __future__ import annotations

import base64
import subprocess

import pytest

from yoke_contracts.machine_qa_failures import HostControlLocalError
from yoke_core.domain import agent_mission_host_copy_cli
from yoke_harness.native_windows import file_copy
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


@pytest.mark.posix_only(reason="runs /bin/sh to emulate the PowerShell reader's exit")
@pytest.mark.parametrize(
    ("exit_code", "code"),
    [
        (file_copy.MISSING_EXIT, "host_copy_file_missing"),
        (file_copy.NOT_REGULAR_EXIT, "host_copy_not_a_file"),
        (file_copy.TOO_LARGE_EXIT, "host_copy_file_too_large"),
        (file_copy.UNREADABLE_EXIT, "host_copy_file_unreadable"),
        (file_copy.LINKED_EXIT, "host_copy_path_has_link"),
        (file_copy.LOCKED_EXIT, "host_copy_file_locked"),
    ],
)
def test_reader_exits_name_their_refusal(tmp_path, exit_code, code):
    destination = tmp_path / "kept.log"
    destination.write_bytes(b"earlier copy")
    transport = _transport(lambda script: ["/bin/sh", "-c", f"exit {exit_code}"])
    refused = _refused(transport, LOG, destination)
    assert refused.code == code
    assert LOG in str(refused)
    assert destination.read_bytes() == b"earlier copy"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["kept.log"]


@pytest.mark.posix_only(reason="runs /bin/sh to emulate the SSH stream")
def test_stream_writes_exact_bytes_and_resolves_the_path(tmp_path):
    scripts = []
    stream = tmp_path / "stream.b64"
    stream.write_bytes(base64.b64encode(PAYLOAD))

    def ssh_argv(script):
        scripts.append(script)
        return ["/bin/cat", str(stream)]

    destination = tmp_path / "cursor.log"
    source = r"C:\Users\yokeqa\AppData\Roaming\Cursor\logs\x\..\cursor.hooks.log"
    assert _copy(_transport(ssh_argv), source, destination) == len(PAYLOAD)
    assert destination.read_bytes() == PAYLOAD
    resolved = r"C:\Users\yokeqa\AppData\Roaming\Cursor\logs\cursor.hooks.log"
    assert scripts[0].startswith(f"$p='{resolved}'; $max=1048576")
    assert "[IO.FileShare]'ReadWrite,Delete'" in scripts[0]
    assert f"$root='{SCRATCH}'" in scripts[0]


def test_reader_guards_scratch_and_links_before_any_lookup():
    script = file_copy.reader_script(LOG, 10, SCRATCH)
    lookup = script.index("Test-Path -LiteralPath $p")
    # The scratch guard compares 8.3 short forms, so an alias cannot pass it.
    assert script.index("ShortPath") < lookup
    assert script.index(f"exit {file_copy.REFUSED_ROOT_EXIT}") < lookup
    # Link components are read from the path itself: SSH cannot traverse them.
    assert script.index("[IO.File]::GetAttributes($step)") < lookup
    assert script.index(f"exit {file_copy.LINKED_EXIT}") < lookup


def test_unstartable_executable_is_a_named_refusal():
    from yoke_harness.native_windows.transport import process_script

    script = process_script(["yoke", "--version"])
    assert "windows_process_start_failed: '+$info.FileName+' did not start" in script
    assert "Recovery: pass the executable by its full path" in script
    assert "exit 127" in script


@pytest.mark.posix_only(reason="runs /bin/sh to emulate the SSH stream")
def test_transport_failure_carries_redacted_stderr(tmp_path):
    transport = _transport(
        lambda script: ["/bin/sh", "-c", "echo 'boom private-secret' >&2; exit 1"]
    )
    refused = _refused(transport, LOG, tmp_path / "out.log")
    assert refused.code == "host_copy_transfer_failed"
    assert "private-secret" not in str(refused)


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
    return transport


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

    assert _refused(transport, str(host / "absent.log"), destination).code == (
        "host_copy_file_missing"
    )
    assert _refused(transport, str(host), destination).code == "host_copy_not_a_file"
    assert _refused(transport, str(source), destination, max_bytes=10).code == (
        "host_copy_file_too_large"
    )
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


@pytest.mark.windows
@pytest.mark.windows_only(reason="runs the PowerShell reader with powershell.exe")
def test_short_name_alias_cannot_reach_the_scratch_root(tmp_path):
    import ctypes

    scratch = tmp_path / "yoke-qa-mission-long-scratch-name"
    (scratch / "exec").mkdir(parents=True)
    (scratch / "exec" / "token.txt").write_text("staged secret")
    buffer = ctypes.create_unicode_buffer(1024)
    ctypes.windll.kernel32.GetShortPathNameW(str(scratch), buffer, 1024)
    alias = buffer.value
    if not alias or alias.casefold() == str(scratch).casefold():
        pytest.skip("this volume generates no 8.3 short names")
    transport = _powershell_transport()
    destination = tmp_path / "copy.txt"
    for source in (alias + r"\exec\token.txt", alias + r"\exec\absent.txt"):
        with pytest.raises(HostCopyRefused) as caught:
            transport.copy_file_to(
                source, destination, max_bytes=1024, refused_root=str(scratch)
            )
        assert caught.value.code == "host_copy_path_in_mission_scratch"
    assert not destination.exists()
