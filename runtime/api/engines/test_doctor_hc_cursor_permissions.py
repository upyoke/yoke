"""Tests for the Cursor machine approval-posture health check."""

from __future__ import annotations

import json
from pathlib import Path

from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector
from yoke_project_checks import check_cursor_permissions as mod


def _run(fn, root: Path, monkeypatch):
    records = RecordCollector()
    fn(None, DoctorArgs(), records)
    assert len(records.results) == 1
    return records.results[0]


def _user_config(tmp_path: Path, monkeypatch, payload) -> None:
    path = tmp_path / "cli-config.json"
    if payload is not None:
        path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(mod, "_USER_CLI_CONFIG", path)


def test_declares_cursor_permission_checks() -> None:
    assert [check.slug for check in mod.PROJECT_HEALTH_CHECKS] == [
        "cursor-approval-posture",
    ]


def test_posture_check_prints_the_settings_to_change(
    monkeypatch, tmp_path,
) -> None:
    _user_config(tmp_path, monkeypatch, {"permissions": {"allow": ["Shell(ls)"]}})

    result = _run(mod.hc_cursor_approval_posture, tmp_path, monkeypatch)

    assert result.result == "WARN"
    assert "Run Everything" in result.detail
    assert "does not allow the yoke command family" in result.detail


def test_posture_check_warns_when_user_config_is_absent(
    monkeypatch, tmp_path,
) -> None:
    _user_config(tmp_path, monkeypatch, None)

    result = _run(mod.hc_cursor_approval_posture, tmp_path, monkeypatch)

    assert result.result == "WARN"
    assert "Run Everything" in result.detail


def test_posture_check_passes_on_an_allowing_config(
    monkeypatch, tmp_path,
) -> None:
    _user_config(
        tmp_path, monkeypatch, {"permissions": {"allow": ["Shell(yoke *)"], "deny": []}},
    )

    result = _run(mod.hc_cursor_approval_posture, tmp_path, monkeypatch)

    assert result.result == "PASS"


def test_posture_check_flags_deny_entries_for_reconciliation(
    monkeypatch, tmp_path,
) -> None:
    _user_config(
        tmp_path,
        monkeypatch,
        {"permissions": {"allow": ["Shell(yoke *)"], "deny": ["Shell(git push*)"]}},
    )

    result = _run(mod.hc_cursor_approval_posture, tmp_path, monkeypatch)

    assert result.result == "WARN"
    assert "permissions.deny carries 1 entry(s)" in result.detail
