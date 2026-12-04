"""Native Windows --view opens FreeRDP on the host's own RDP listener."""

from __future__ import annotations

from contextlib import contextmanager
import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from yoke_contracts.machine_config.capability_secret_store import (
    store_test_machine_secret,
)
from yoke_contracts.test_machine_types import HostActionResult
from yoke_harness import desktop_access, rdp_certificate_pin, rdp_desktop_client as viewer
from yoke_harness import ssh_native_windows_host_operations as native_operations
from yoke_harness.native_windows import console

from runtime.api.domain.rdp_desktop_view_test_support import Client, PASSWORD

SETTINGS = {
    "resource_name": "windows-native-lab",
    "os": "windows",
    "host": "windows-native-lab.tail.ts.net",
    "user": "yokeqa",
    "desktop_route": "direct",
    "desktop_protocol": "rdp",
    "desktop_port": "3389",
    "desktop_user": "winnative\\yokeqa",
}
FINGERPRINT = "ab" * 32
ACTIVE = HostActionResult(True, {"desktop_session": "windows_console", "resolution": "1920x1080"})
DISCONNECTED = HostActionResult(
    False,
    {
        "diagnostic": "windows_console_session_missing: lab session 1 is not on the console",
        "recovery": console.RECOVERY,
    },
    "windows_console_not_ready",
)


@pytest.fixture
def launched(tmp_path, monkeypatch):
    """Record the FreeRDP argv and stdin; forbid any SSH run or geometry probe."""
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "machine"))
    store_test_machine_secret("windows-native-lab", "desktop_password", PASSWORD)
    store_test_machine_secret("windows-native-lab", "ssh_private_key", "fixture-key")
    state = {"pins": [], "forward": [], "probes": [], "console": [ACTIVE], "status": []}

    class Control:
        def __init__(self, *, settings, key_path):
            self.host = settings["host"]
            assert key_path.read_text().strip() == "fixture-key"

        def _run(self, script, **kw):
            assert "status.json" in script and "Add-Type" not in script
            return subprocess.CompletedProcess([], 0, state["status"].pop(0), "")

    def probe(control):
        state["probes"].append((control.host, list(state["forward"])))
        return state["console"].pop(0) if len(state["console"]) > 1 else state["console"][0]

    monkeypatch.setattr(native_operations, "SshNativeWindowsHostOperations", Control)
    monkeypatch.setattr(console, "probe_console", probe)
    monkeypatch.setattr(console, "RETURN_POLL_SECONDS", 0)
    monkeypatch.setattr(viewer.shutil, "which", lambda name: "/tools/sdl-freerdp")
    monkeypatch.setattr(
        rdp_certificate_pin,
        "pinned_certificate",
        lambda host, port, error, yoke_home: state["pins"].append((host, port))
        or FINGERPRINT,
    )
    for module in (desktop_access.subprocess, viewer.subprocess):
        monkeypatch.setattr(
            module, "run", lambda *a, **kw: pytest.fail(f"remote command ran: {a}")
        )
    monkeypatch.setattr(
        desktop_access, "_prepare_desktop", lambda *a: pytest.fail("XFCE prepared")
    )
    mkstemp = desktop_access.tempfile.mkstemp

    def no_password_file(**kw):
        assert kw.get("suffix") != ".password", "password file created"
        return mkstemp(**kw)

    monkeypatch.setattr(desktop_access.tempfile, "mkstemp", no_password_file)

    @contextmanager
    def forward(project, settings):
        state["forward"].append("open")
        if settings["desktop_route"] == "ssh-forward":
            yield "127.0.0.1", 49152, settings["desktop_user"]
        else:
            yield settings["host"], int(settings["desktop_port"]), settings["desktop_user"]
        state["forward"].append("close")

    def popen(argv, **kw):
        state["argv"] = argv
        process = Client()
        stream = process.stdin
        stream.close = lambda: state.setdefault("stdin", stream.getvalue())
        state["kw"] = kw
        return process

    monkeypatch.setattr(viewer, "desktop_forward", forward)
    monkeypatch.setattr(viewer.subprocess, "Popen", popen)
    return state


def _view(settings):
    announced = []
    desktop_access.open_desktop_access(
        project="yoke",
        test_machine="windows-native-lab",
        settings=settings,
        announce=announced.append,
        view=True,
    )
    [result] = announced
    Path(result.pop("log_path")).unlink()
    return result


def test_direct_route_pins_the_certificate_and_feeds_the_password_on_stdin(launched):
    result = _view(SETTINGS)
    argv = launched["argv"]
    assert launched["pins"] == [("windows-native-lab.tail.ts.net", 3389)]
    assert "/v:windows-native-lab.tail.ts.net:3389" in argv
    assert f"/cert:fingerprint:sha256:{FINGERPRINT}" in argv
    assert "/cert:ignore" not in argv
    assert "/d:winnative" in argv and "/u:yokeqa" in argv and "/d:" not in argv
    assert "/from-stdin:force" in argv and "/f" in argv
    assert "/size:1920x1080" in argv and "/smart-sizing:1920x1080" in argv
    assert not any(arg.startswith(("/dynamic-resolution", "/bpp:")) for arg in argv)
    assert launched["stdin"] == PASSWORD + "\n"
    assert PASSWORD not in repr(argv) + repr(launched["kw"]) + json.dumps(result)
    assert launched["forward"] == ["open", "close"]
    assert result == {
        "user": "winnative\\yokeqa",
        "desktop_session": "native", "resolution": "1920x1080",
        "certificate_sha256": FINGERPRINT,
        "viewer": "closed",
        "client_exit_code": 0,
        "windows_console": "returned",
    }
    # The console check runs over SSH after the viewer and its route closed.
    assert launched["probes"] == [("windows-native-lab.tail.ts.net", ["open", "close"])]


def test_ssh_forward_ignores_the_loopback_certificate(launched):
    result = _view({**SETTINGS, "desktop_route": "ssh-forward", "user": "yokeqa"})
    argv = launched["argv"]
    assert launched["pins"] == []
    assert "/cert:ignore" in argv and "/v:127.0.0.1:49152" in argv
    assert "certificate_sha256" not in result and "display" not in result
    assert result["desktop_session"] == "native"


def test_bare_user_keeps_an_empty_domain(launched):
    _view({**SETTINGS, "desktop_user": "yokeqa"})
    assert "/u:yokeqa" in launched["argv"] and "/d:" in launched["argv"]


def test_begin_view_opens_the_native_viewer_until_close(launched):
    opened = desktop_access.begin_desktop_view(
        project="yoke", test_machine="windows-native-lab", settings=SETTINGS
    )
    assert launched["forward"] == ["open"]
    assert opened.session == {"desktop_session": "native", "resolution": "1920x1080", "certificate_sha256": FINGERPRINT}
    opened.close()
    Path(opened.log_path).unlink()
    assert launched["forward"] == ["open", "close"]


def test_view_waits_for_the_console_task_to_return_the_session(launched):
    launched["console"] = [DISCONNECTED, ACTIVE]
    assert _view(SETTINGS)["windows_console"] == "returned"
    assert len(launched["probes"]) == 2


def test_view_refuses_when_the_console_stays_disconnected(launched, monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(console, "RETURN_WAIT_SECONDS", 0)
    launched["console"] = [DISCONNECTED]
    launched["status"] = ["YOKE_CONSOLE_STATUS_MISSING"]
    with pytest.raises(desktop_access.DesktopAccessError) as refused:
        _view(SETTINGS)
    message = str(refused.value)
    assert message.startswith("windows_console_not_ready: the lab account did not return")
    assert "tscon SESSION /dest:console" in message and "release the" in message
    assert "; console-return task missing or stale: re-provision this lab; recovery:" in message
    assert len(launched["probes"]) == 1 and launched["status"] == []


@pytest.mark.parametrize(
    "record, shown",
    [
        ({"version": 2, "started": "T0"},
         "last run started at T0 and never finished: Task Scheduler terminated it"),
        ({"version": 2, "started": "T0", "ended": "T1", "outcome": "failed: windows_console_occupied: x",
          "tscon_exit_code": None, "session_state": "session 2 Disconnected"},
         "last run T0 to T1: failed: windows_console_occupied: x; tscon exit not run; "
         "lab session after: session 2 Disconnected"),
    ],
)
def test_view_refusal_prints_the_console_task_record(launched, monkeypatch, record, shown):
    monkeypatch.setattr(console, "RETURN_WAIT_SECONDS", 0)
    launched["console"] = [DISCONNECTED]
    launched["status"] = [json.dumps(record)]
    with pytest.raises(desktop_access.DesktopAccessError) as refused:
        _view(SETTINGS)
    assert f"is not on the console; console-return task v2: {shown}; recovery:" in str(refused.value)


def test_view_without_the_ssh_key_refuses_before_opening_the_viewer(launched, tmp_path):
    from yoke_contracts.machine_config.capability_secret_store import (
        test_machine_secret_path,
    )

    test_machine_secret_path("windows-native-lab", "ssh_private_key").unlink()
    with pytest.raises(desktop_access.DesktopAccessError, match="desktop_ssh_key_missing"):
        _view(SETTINGS)
    assert "argv" not in launched and launched["forward"] == []
