"""Windows host-copy checks the opened file on the host and again on its report.

Every case stubs the host report: no test stages a payload in a scratch root
or builds a bypass fixture. The handshake runs through /bin/sh in place of
SSH and PowerShell, so it exercises the same stream code a Test Machine uses.
"""

from __future__ import annotations

import base64
import gzip
import json
import shlex

import pytest

from yoke_contracts.windows_powershell import encoded
from yoke_harness import remote_file_copy
from yoke_harness.native_windows import file_copy
from yoke_harness.native_windows.transport import WindowsTransport
from yoke_harness.remote_file_copy import HostCopyRefused

SCRATCH = r"C:\Users\yokeqa\AppData\Local\Temp\yoke-qa-mission"
LOG = r"C:\Users\yokeqa\AppData\Roaming\Cursor\logs\cursor.hooks.log"
MAX = 1024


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
        "allowed": True,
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


def test_paths_compare_ordinally_ignoring_case_like_the_reader():
    inside = "\\\\?\\" + SCRATCH.lower() + r"\exec\token.txt"
    assert _refusal(_report(final=inside)).code == "host_copy_path_in_mission_scratch"
    # A sibling sharing the root's prefix is not inside it.
    _validate(_report(final="\\\\?\\" + SCRATCH + r"2\token.txt", long=SCRATCH + r"2\token.txt"))
    assert file_copy._same(LOG.lower(), LOG) and not file_copy._same(LOG, LOG + ".x")
    script = file_copy.reader_script(LOG, SCRATCH, MAX)
    assert "-ieq" not in script and "-ine" not in script
    assert script.count("[StringComparison]::OrdinalIgnoreCase") == 2
    # The fixed Win32 prefixes compare exactly.
    assert script.count("[StringComparison]::Ordinal)") == 2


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


@pytest.mark.parametrize("allowed", [False, None, "true"])
def test_a_host_that_declined_to_stream_is_refused(allowed):
    refused = _refusal(_report(allowed=allowed))
    assert refused.code == "host_copy_transfer_failed"
    assert "declined to stream" in str(refused)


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


def test_reader_frame_carries_the_script_compressed():
    script = file_copy.reader_script(LOG, SCRATCH, MAX)
    frame = file_copy.reader_frame(script)
    header, body = frame.split(b":", 1)
    assert int(header, 16) == len(body) < len(script)
    assert gzip.decompress(base64.b64decode(body)).decode("utf-8") == script


def test_reader_checks_the_open_file_before_any_byte_and_takes_no_late_input():
    script = file_copy.reader_script(LOG, SCRATCH, MAX)
    assert script.startswith(f"$p='{LOG}'; $root='{SCRATCH}'; $max={MAX}")
    opened = script.index("[IO.File]::Open($p")
    assert script.index("[IO.File]::GetAttributes($step)") < opened
    assert script.index("GetFinalPathNameByHandleW($handle") < opened
    gate = script.index("$report.allowed=")
    assert opened < gate < script.index("ConvertTo-Json") < script.index("if($refused)")
    assert script.index("if($refused)") < script.index("$s.Read($buffer")
    # All input arrives before the command starts: nothing reads stdin later.
    assert "Read-YokeFrame" not in script and "OpenStandardInput" not in script


def _sh_host(tmp_path, report, payload: bytes, max_bytes: int):
    """A /bin/sh stand-in that answers like the PowerShell reader."""
    # Its files stay out of the controller's directory: a killed stand-in may or
    # may not have created stdin.bin by then.
    host = tmp_path / "host"
    host.mkdir()
    stream = host / "stream.b64"
    stream.write_bytes(base64.b64encode(payload))
    seen = host / "stdin.bin"
    line = shlex.quote(json.dumps(report))
    # Like portable OpenSSH, the session ends only once the reader's stdin does.
    command = f"printf '%s\\n' {line}; cat {stream}; cat > {seen}"
    frame = file_copy.reader_frame(file_copy.reader_script(LOG, SCRATCH, max_bytes))

    def ssh_argv(script):
        assert script == file_copy.BOOTSTRAP
        return ["/bin/sh", "-c", command]

    transport = WindowsTransport.__new__(WindowsTransport)
    transport.secret_values = ()
    transport._ssh_argv = ssh_argv
    return transport, seen, frame


@pytest.mark.posix_only(reason="runs /bin/sh in place of the SSH reader")
def test_accepted_report_streams_the_opened_file(tmp_path, monkeypatch):
    # Stdin left open after the report would hold the session to this bound.
    monkeypatch.setattr(remote_file_copy, "COPY_TIMEOUT_SECONDS", 20)
    payload = bytes(range(256)) * 300
    transport, seen, frame = _sh_host(
        tmp_path, _report(length=len(payload)), payload, len(payload)
    )
    destination = tmp_path / "copy.log"
    written = transport.copy_file_to(
        LOG, destination, max_bytes=len(payload), refused_root=SCRATCH
    )
    assert written == len(payload) and destination.read_bytes() == payload
    # The reader frame is the whole input: nothing follows the report.
    assert seen.read_bytes() == frame


@pytest.mark.posix_only(reason="runs /bin/sh in place of the SSH reader")
def test_a_report_the_controller_refuses_keeps_the_destination(tmp_path):
    # Even a host that streamed anyway publishes nothing.
    report = _report(final="\\\\?\\" + SCRATCH + r"\exec\token.txt")
    transport, _, _ = _sh_host(tmp_path, report, b"never copied", MAX)
    destination = tmp_path / "controller" / "kept.log"
    destination.parent.mkdir()
    destination.write_bytes(b"earlier copy")
    with pytest.raises(HostCopyRefused) as caught:
        transport.copy_file_to(LOG, destination, max_bytes=MAX, refused_root=SCRATCH)
    assert caught.value.code == "host_copy_path_in_mission_scratch"
    assert destination.read_bytes() == b"earlier copy"
    assert [p.name for p in destination.parent.iterdir()] == ["kept.log"]
