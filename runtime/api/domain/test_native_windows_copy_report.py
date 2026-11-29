"""Windows host-copy validates the host's report on the opened file, then streams.

Every case stubs the host report: no test stages a payload in a scratch root
or builds a bypass fixture. The handshake runs through /bin/sh in place of
SSH and PowerShell, so it exercises the same stream code a Test Machine uses.
"""

from __future__ import annotations

import base64
import json
import re
import shlex
import subprocess

import pytest

from yoke_contracts.windows_powershell import encoded
from yoke_harness.native_windows import file_copy
from yoke_harness.native_windows.transport import WindowsTransport
from yoke_harness.remote_file_copy import HostCopyRefused

SCRATCH = r"C:\Users\yokeqa\AppData\Local\Temp\yoke-qa-mission"
LOG = r"C:\Users\yokeqa\AppData\Roaming\Cursor\logs\cursor.hooks.log"
MAX = 1024
NONCE = "0123456789abcdef" * 2


def _report(**changes):
    report = {
        "root": "\\\\?\\" + SCRATCH,
        "root_state": "present",
        "ancestor": "\\\\?\\" + LOG,
        "final": "\\\\?\\" + LOG,
        "long": LOG,
        "links": 1,
        "attributes": 0x20,
        "length": 10,
    }
    report.update(changes)
    return {key: value for key, value in report.items() if value is not None}


def _validate(report, **kwargs):
    file_copy.validate_report(
        report, path=LOG, max_bytes=MAX, refused_root=SCRATCH, **kwargs
    )


def _refusal(report, **kwargs) -> HostCopyRefused:
    with pytest.raises(HostCopyRefused) as caught:
        _validate(report, **kwargs)
    assert "Recovery: " in str(caught.value)
    return caught.value


def test_a_plain_bounded_file_passes():
    _validate(_report())
    # 8.3 aliases expand to the same long path the handle reports.
    _validate(_report(long=LOG.upper()))


@pytest.mark.parametrize(
    "report",
    [
        # An alias or link whose opened file resolves into the scratch root.
        _report(final="\\\\?\\" + SCRATCH + r"\exec\token.txt"),
        # A missing name under the scratch root refuses as scratch, not missing.
        _report(ancestor="\\\\?\\" + SCRATCH + r"\exec", error="missing",
                final=None, long=None, links=None, attributes=None, length=None),
        _report(ancestor="\\\\?\\" + SCRATCH.upper(), error="locked"),
    ],
)
def test_scratch_containment_runs_first_on_resolved_paths(report):
    assert _refusal(report).code == "host_copy_path_in_mission_scratch"


@pytest.mark.parametrize(
    "root_fields",
    [
        {"root_state": "unknown", "root": None},
        {"root_state": None, "root": None},
        {"root_state": None},
        {"root_state": "present", "root": None},
        {"root_state": "present", "root": ""},
        {"root_state": "gone", "root": None},
    ],
)
def test_uninspectable_protected_root_fails_closed_before_any_classification(root_fields):
    # A report that would otherwise pass, or name another refusal, stops first.
    for changes in ({}, {"error": "missing"}, {"links": 2}):
        refused = _refusal(_report(**{**changes, **root_fields}))
        assert refused.code == "host_copy_path_in_mission_scratch"
        assert "could not confirm the identity" in str(refused)


def test_confirmed_absent_protected_root_still_copies_and_classifies():
    _validate(_report(root_state="absent", root=None))
    refused = _refusal(_report(root_state="absent", root=None, links=2))
    assert refused.code == "host_copy_path_has_link"


def test_unprotected_copy_needs_no_root_identity():
    file_copy.validate_report(
        _report(root=None), path=LOG, max_bytes=MAX, refused_root=""
    )


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"error": "linked"}, "host_copy_path_has_link"),
        ({"error": "directory"}, "host_copy_not_a_file"),
        ({"error": "unreadable"}, "host_copy_file_unreadable"),
        ({"error": "locked"}, "host_copy_file_locked"),
        # The open handle names another path: a link or second name.
        ({"final": r"\\?\D:\elsewhere\cursor.hooks.log"}, "host_copy_path_has_link"),
        ({"long": None}, "host_copy_path_has_link"),
        ({"links": 2}, "host_copy_path_has_link"),
        ({"links": None}, "host_copy_path_has_link"),
        ({"attributes": 0x420}, "host_copy_path_has_link"),
        ({"length": MAX + 1}, "host_copy_file_too_large"),
        ({"length": None}, "host_copy_file_too_large"),
    ],
)
def test_each_reported_ambiguity_names_its_refusal(changes, code):
    assert _refusal(_report(**changes)).code == code


def test_missing_file_recovery_uses_windows_tooling():
    refused = _refusal(_report(error="missing", final=None))
    assert refused.code == "host_copy_file_missing"
    assert "Get-ChildItem -Force -LiteralPath" in str(refused)
    assert "/bin/ls" not in str(refused)


def test_unexpected_host_error_is_bounded_and_redacted():
    refused = _refusal(
        _report(error="failed: disk said private-secret"),
        secret_values=("private-secret",),
    )
    assert refused.code == "host_copy_transfer_failed"
    assert "private-secret" not in str(refused)


def test_bootstrap_fits_the_encoded_command_limit():
    transport = WindowsTransport.__new__(WindowsTransport)
    transport.admin_refusal = None
    transport.connection_prefix = lambda: ["ssh", "host"]
    argv = transport._ssh_argv(file_copy.BOOTSTRAP)
    assert argv[:2] == ["ssh", "host"]
    assert len(encoded(file_copy.BOOTSTRAP)) < 6000


def test_reader_reads_links_before_lookup_and_streams_after_the_go_ahead():
    script = file_copy.reader_script(LOG, SCRATCH, NONCE)
    assert script.startswith(f"$p='{LOG}'; $root='{SCRATCH}'")
    opened = script.index("[IO.File]::Open($p")
    assert script.index("[IO.File]::GetAttributes($step)") < opened
    assert script.index("GetFinalPathNameByHandleW($handle") < opened
    assert opened < script.index("ConvertTo-Json")
    # Streaming waits for the go-ahead file and its token; no second stdin frame.
    assert "Read-YokeFrame" not in script
    waits = script.index("[IO.File]::Exists($go)")
    assert script.index("ConvertTo-Json") < waits < script.index("$given -cne $nonce")
    assert script.index("$given -cne $nonce") < script.index("$s.Read($buffer")


GO = r"C:\Users\yokeqa\AppData\Local\Temp\yoke-copy-" + "ab" * 16 + ".go"


def _sh_host(tmp_path, report, payload: bytes):
    """A /bin/sh stand-in that answers like the PowerShell reader.

    It reads the reader frame, prints the report, waits for the go-ahead flag
    the stubbed second SSH command creates, then streams.
    """
    stream = tmp_path / "stream.b64"
    stream.write_bytes(base64.b64encode(payload))
    seen = tmp_path / "stdin.bin"
    flag = tmp_path / "go.flag"
    line = shlex.quote(json.dumps(report))
    script_frame = len(file_copy.frame_bytes(file_copy.reader_script(LOG, SCRATCH, NONCE).encode()))
    command = (
        f"head -c {script_frame} > {seen}; printf '%s\\n' {line}; "
        f"while [ ! -f {flag} ]; do sleep 0.05; done; cat {stream}"
    )
    go_scripts = []

    def ssh_argv(script):
        assert script == file_copy.BOOTSTRAP
        return ["/bin/sh", "-c", command]

    def run(script, *, timeout):
        go_scripts.append(script)
        flag.touch()
        return subprocess.CompletedProcess([], 0, "", "")

    transport = WindowsTransport.__new__(WindowsTransport)
    transport.secret_values = ()
    transport._ssh_argv = ssh_argv
    transport._run = run
    return transport, seen, go_scripts


def _sent_nonce(seen) -> str:
    frame = seen.read_bytes()
    script = base64.b64decode(frame[9:]).decode()
    return re.search(r"\$nonce='([0-9a-f]{32})'", script).group(1)


@pytest.mark.posix_only(reason="runs /bin/sh in place of the SSH reader")
def test_accepted_report_streams_the_opened_file_after_the_go_ahead(tmp_path):
    payload = bytes(range(256)) * 300
    transport, seen, go_scripts = _sh_host(
        tmp_path, _report(length=len(payload), go=GO), payload
    )
    destination = tmp_path / "copy.log"
    written = transport.copy_file_to(
        LOG, destination, max_bytes=len(payload), refused_root=SCRATCH
    )
    assert written == len(payload) and destination.read_bytes() == payload
    # The second command writes the same one-time token the reader frame carried.
    assert go_scripts == [file_copy.go_ahead_script(GO, _sent_nonce(seen))]


@pytest.mark.posix_only(reason="runs /bin/sh in place of the SSH reader")
@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"final": "\\\\?\\" + SCRATCH + r"\exec\token.txt", "go": GO},
         "host_copy_path_in_mission_scratch"),
        ({"go": None}, "host_copy_transfer_failed"),
        ({"go": r"C:\Users\yokeqa\Desktop\anything.txt"}, "host_copy_transfer_failed"),
    ],
)
def test_refused_report_sends_no_go_ahead_and_keeps_the_destination(tmp_path, changes, code):
    transport, seen, go_scripts = _sh_host(tmp_path, _report(**changes), b"never copied")
    destination = tmp_path / "kept.log"
    destination.write_bytes(b"earlier copy")
    with pytest.raises(HostCopyRefused) as caught:
        transport.copy_file_to(LOG, destination, max_bytes=MAX, refused_root=SCRATCH)
    assert caught.value.code == code
    assert go_scripts == []
    assert destination.read_bytes() == b"earlier copy"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["kept.log", "stdin.bin", "stream.b64"]


def test_go_ahead_renames_a_complete_token_into_place():
    script = file_copy.go_ahead_script(GO, NONCE)
    write = script.index(f"WriteAllText('{GO}.partial','{NONCE}')")
    assert write < script.index(f"Move-Item -LiteralPath '{GO}.partial' -Destination '{GO}'")
