"""Tests for the Cursor hook event check."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector
from yoke_project_checks import check_cursor_hooks as mod


def _run(fn, root: Path, monkeypatch):
    monkeypatch.setattr(mod, "_resolve_repo_root", lambda: str(root))
    records = RecordCollector()
    fn(None, DoctorArgs(), records)
    assert len(records.results) == 1
    return records.results[0]


def test_declares_cursor_checks() -> None:
    assert [check.slug for check in mod.PROJECT_HEALTH_CHECKS] == [
        "cursor-hook-events",
    ]


def _seed_events(root: Path, hooks: dict) -> None:
    canonical = root / "runtime" / "harness" / "cursor" / "hooks.json"
    canonical.parent.mkdir(parents=True, exist_ok=True)
    canonical.write_text(
        json.dumps({"version": 1, "hooks": hooks}, indent=2) + "\n",
        encoding="utf-8",
    )


def _every_required_event() -> dict:
    return {
        event: [{"command": f"yoke hook evaluate {event}"}]
        for event in mod._REQUIRED_EVENTS
    }


def test_required_events_pass_with_nothing_wired_in_the_stream(
    monkeypatch, tmp_path: Path
) -> None:
    _seed_events(tmp_path, _every_required_event())

    assert _run(mod.hc_cursor_hook_events, tmp_path, monkeypatch).result == "PASS"


def test_a_hook_inside_the_generation_stream_fails(monkeypatch, tmp_path: Path) -> None:
    """Cursor holds the stream open across the hook, so any entry on that
    event kills the run with a transport error naming nothing hook-shaped.
    The check has to name the event, not just the symptom."""
    hooks = _every_required_event()
    hooks["afterAgentThought"] = [{"command": "echo {}"}]
    _seed_events(tmp_path, hooks)

    record = _run(mod.hc_cursor_hook_events, tmp_path, monkeypatch)

    assert record.result == "FAIL"
    assert "afterAgentThought" in record.detail
    assert "WritableIterable is closed" in record.detail
