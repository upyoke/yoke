"""`yoke status` fails when its machine-registry read loses the database."""

from __future__ import annotations

from pathlib import Path

import pytest

from yoke_cli.config import status_machine_registry as registry


def _attach(monkeypatch: pytest.MonkeyPatch, machine: dict) -> dict:
    monkeypatch.setattr(
        "yoke_contracts.machine_config.runtime.machine_id", lambda path: "m-1"
    )
    monkeypatch.setattr(registry, "show_this_machine", lambda path: machine)
    report = {"ok": True, "issues": [], "server": {"reachable": True}}
    return registry.attach_machine_registry(report, Path("/unused/config.json"))


def test_connection_loss_in_machine_read_fails_status(monkeypatch):
    report = _attach(
        monkeypatch,
        {
            "machine_id": "m-1",
            "registered": False,
            "reason": "control_plane_connection_lost: SSL error: unexpected eof",
        },
    )

    assert report["ok"] is False
    issue = report["issues"][-1]
    assert issue["severity"] == "error"
    assert issue["code"] == "control_plane_connection_lost"
    assert "yoke status" in issue["hint"]


def test_unregistered_machine_keeps_status_ok(monkeypatch):
    report = _attach(
        monkeypatch,
        {"machine_id": "m-1", "registered": False, "reason": "machine_not_found: m-1"},
    )

    assert report["ok"] is True
    assert report["issues"] == []
