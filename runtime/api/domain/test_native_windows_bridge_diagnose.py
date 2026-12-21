"""Native Windows bridge diagnosis submits one ordered row per real capability."""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.api.domain import machine_qa_host_test_support as host_support
from runtime.api.domain.machine_operation_test_support import (
    operation_receipts,
    run_operation,
)
from runtime.api.domain.machine_qa_test_support import FakeHostControl, make_conn
from yoke_contracts.machine_qa_host_control import (
    NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS,
)
from yoke_contracts.test_machine_types import HostActionResult
from yoke_harness.native_windows import terminal_bridge
from yoke_harness.native_windows.terminal_bridge import diagnose_native_terminal


class ScriptedTerminal:
    """A console that behaves as scripted and records what it was asked."""

    def __init__(self, *, launch=True, send=True, echo=True, close=True):
        self.behaviour = {"launch": launch, "send": send, "echo": echo, "close": close}
        self.sent: list[str] = []
        self.closed = False
        self.pid = None

    def __call__(self, _control):
        return self

    def launch(self, entry_surface, size=(120, 40)):
        if isinstance(self.behaviour["launch"], Exception):
            raise self.behaviour["launch"]
        self.pid = 4242 if self.behaviour["launch"] else None
        return self.behaviour["launch"]

    def send(self, text, *, submit=True):
        self.sent.append(text)
        return self.behaviour["send"]

    def wait_for(self, expected, deadline, progress_callback=None):
        if not self.behaviour["echo"]:
            return None
        # A real console shows the typed line and then what it printed.
        typed = self.sent[-1]
        assert expected not in typed, "the typed command must not contain the token"
        return f"PS> {typed}\n{expected}\n"

    def transcript(self):
        return "PS> " + (self.sent[-1] if self.sent else "")

    def close(self):
        self.closed = True
        return self.behaviour["close"]


class WindowsControl(FakeHostControl):
    def __init__(self, *, capture_ok=True, **kwargs):
        super().__init__(**kwargs)
        self.capture_ok = capture_ok

    def capture_screenshot(self, *, focused_window=False):
        if not self.capture_ok:
            return HostActionResult(
                False, {"recovery": "unlock the desktop"}, "windows_desktop_capture_failed"
            )
        return HostActionResult(
            True,
            {
                "os": "windows",
                "sha256": "0" * 64,
                "artifact_token": "desktop",
                "capture_artifact": {"token": "desktop", "content_base64": "AA=="},
            },
        )

    def diagnose_terminal_bridge(self):
        return diagnose_native_terminal(self)


def _rows(result):
    return {row["name"]: row for row in result.evidence["checks"]}


def test_a_healthy_console_passes_every_capability_in_order(monkeypatch):
    terminal = ScriptedTerminal()
    monkeypatch.setattr(terminal_bridge, "WindowsTerminal", terminal)

    result = diagnose_native_terminal(WindowsControl())

    assert result.ok and result.error_code is None
    names = [row["name"] for row in result.evidence["checks"]]
    assert names == list(NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS)
    assert all(row["ok"] for row in result.evidence["checks"])
    screenshot = _rows(result)["windows_desktop_screenshot"]
    assert "capture_artifact" not in screenshot
    assert "artifact_token" not in screenshot
    assert terminal.closed


@pytest.mark.parametrize(
    ("terminal", "capture_ok", "failed", "error_code"),
    [
        (
            ScriptedTerminal(launch=False),
            True,
            {"windows_console_launch", "windows_console_input_transcript"},
            "windows_terminal_launch_timeout",
        ),
        (
            ScriptedTerminal(launch=RuntimeError("scheduler refused")),
            True,
            {"windows_console_launch", "windows_console_input_transcript"},
            "windows_terminal_unavailable",
        ),
        (
            ScriptedTerminal(send=False),
            True,
            {"windows_console_input_transcript"},
            "windows_terminal_input_failed",
        ),
        (
            ScriptedTerminal(echo=False),
            True,
            {"windows_console_input_transcript"},
            "windows_terminal_transcript_timeout",
        ),
        (
            ScriptedTerminal(),
            False,
            {"windows_desktop_screenshot"},
            "windows_desktop_capture_failed",
        ),
        (
            ScriptedTerminal(close=False),
            True,
            {"windows_console_cleanup"},
            "windows_terminal_cleanup_failed",
        ),
    ],
)
def test_each_failure_names_its_capability_and_still_cleans_up(
    monkeypatch, terminal, capture_ok, failed, error_code
):
    monkeypatch.setattr(terminal_bridge, "WindowsTerminal", terminal)

    result = diagnose_native_terminal(WindowsControl(capture_ok=capture_ok))

    assert not result.ok
    assert result.error_code == error_code
    rows = _rows(result)
    assert list(rows) == list(NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS)
    assert {name for name, row in rows.items() if not row["ok"]} == failed
    assert all(rows[name]["recovery"] for name in failed)
    assert terminal.closed


@pytest.fixture
def windows_machine(monkeypatch):
    settings = {**host_support.TEST_MACHINE_SETTINGS, "os": "windows"}
    monkeypatch.setattr(host_support, "TEST_MACHINE_SETTINGS", settings)


@pytest.mark.parametrize("healthy", [True, False])
def test_a_windows_diagnosis_submits_its_genuine_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows_machine, healthy
) -> None:
    conn = make_conn()
    host_support.configure_test_machine(conn, tmp_path, monkeypatch)
    monkeypatch.setattr(
        terminal_bridge, "WindowsTerminal", ScriptedTerminal(echo=healthy)
    )

    submitted, _execution = run_operation("bridge_diagnose", control=WindowsControl())

    assert submitted.primary_success, submitted.error
    expected_status = "verified" if healthy else "error"
    assert submitted.result_payload["status"] == expected_status
    [receipt] = operation_receipts(conn)
    assert [check["name"] for check in receipt["checks"]] == list(
        NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS
    )
    if not healthy:
        assert receipt["error_code"] == "windows_terminal_transcript_timeout"
        row = receipt["checks"][1]
        assert row["typed"].startswith("Write-Host ('YOKE_BRIDGE_'")
        assert row["observed"] == "PS> " + row["typed"]
