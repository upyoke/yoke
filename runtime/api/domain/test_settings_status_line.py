"""Seeding Claude's status line in a checkout's local settings without taking it over.

Claude allows one status line per session and it is the only surface that
states the served context window, so this pass has to do two things that
pull against each other: reach every installed project, and never overwrite
a status line an operator wrote. These pin both halves, plus the uninstall
that must remove only what the install actually seeded.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.settings_status_line import (
    apply_settings_status_line,
    preview_settings_status_line,
    remove_settings_status_line,
)


_MANAGED = {"type": "command", "command": "/bin/sh -c 'yoke hook status-line'"}
_SETTINGS = ".claude/settings.local.json"
_TEAM = ".claude/settings.json"


def _write_settings(root: Path, payload: dict) -> Path:
    target = root / _SETTINGS
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return target


def _read_settings(root: Path) -> dict:
    return json.loads((root / _SETTINGS).read_text(encoding="utf-8"))


def test_a_project_with_no_status_line_gets_yokes(tmp_path: Path) -> None:
    _write_settings(tmp_path, {"hooks": {}})

    record, report = apply_settings_status_line(tmp_path, _MANAGED)

    assert record == {"file": _SETTINGS, "seeded": True, "value": _MANAGED}
    assert report["changed"]
    assert _read_settings(tmp_path)["statusLine"] == _MANAGED


def test_an_operators_own_status_line_is_never_overwritten(tmp_path: Path) -> None:
    """Taking the slot from under an operator is the failure to prevent."""
    theirs = {"type": "command", "command": "my-statusline.sh"}
    _write_settings(tmp_path, {"hooks": {}, "statusLine": theirs})

    record, report = apply_settings_status_line(tmp_path, _MANAGED)

    assert record == {"file": _SETTINGS, "seeded": False}
    assert not report["changed"]
    assert _read_settings(tmp_path)["statusLine"] == theirs


def test_the_kept_line_says_what_the_project_gives_up(tmp_path: Path) -> None:
    """Silence would read as "the attestation is broken" rather than a choice."""
    _write_settings(
        tmp_path,
        {"statusLine": {"type": "command", "command": "mine.sh"}},
    )

    _record, report = apply_settings_status_line(tmp_path, _MANAGED)

    assert "context_window_tokens" in " ".join(report["actions"])


def test_a_refresh_converges_yokes_own_line(tmp_path: Path) -> None:
    previous = {"type": "command", "command": "previous-yoke-status-line"}
    record, _ = apply_settings_status_line(tmp_path, previous)

    record, report = apply_settings_status_line(tmp_path, _MANAGED, record)

    assert report["changed"]
    assert _read_settings(tmp_path)["statusLine"] == _MANAGED
    assert remove_settings_status_line(tmp_path, record) == {"removed": True}
    assert "statusLine" not in _read_settings(tmp_path)


@pytest.mark.parametrize("legacy", [False, True])
def test_refresh_keeps_an_edit_to_the_seeded_line(tmp_path: Path, legacy: bool) -> None:
    record, _ = apply_settings_status_line(tmp_path, _MANAGED)
    if legacy:
        record = {"file": _SETTINGS, "seeded": True}
    theirs = {"type": "command", "command": "mine.sh"}
    _write_settings(tmp_path, {"statusLine": theirs})

    record, report = apply_settings_status_line(tmp_path, _MANAGED, record)

    assert not report["changed"]
    assert _read_settings(tmp_path)["statusLine"] == theirs
    assert remove_settings_status_line(tmp_path, record) == {"removed": False}


def test_refresh_confirms_a_legacy_seed_only_when_it_matches(tmp_path: Path) -> None:
    _write_settings(tmp_path, {"statusLine": dict(_MANAGED)})
    legacy = {"file": _SETTINGS, "seeded": True}

    record, report = apply_settings_status_line(tmp_path, _MANAGED, legacy)

    assert not report["changed"]
    assert record == {**legacy, "value": _MANAGED}
    assert remove_settings_status_line(tmp_path, record) == {"removed": True}


@pytest.mark.parametrize("legacy", [False, True])
def test_uninstall_keeps_an_edit_to_the_seeded_line(tmp_path: Path, legacy: bool) -> None:
    record, _ = apply_settings_status_line(tmp_path, _MANAGED)
    if legacy:
        record = {"file": _SETTINGS, "seeded": True}
    theirs = {"type": "command", "command": "mine.sh"}
    _write_settings(tmp_path, {"statusLine": theirs})

    assert remove_settings_status_line(tmp_path, record) == {"removed": False}
    assert _read_settings(tmp_path)["statusLine"] == theirs


def test_uninstall_keeps_an_unconfirmed_legacy_seed(tmp_path: Path) -> None:
    _write_settings(tmp_path, {"statusLine": dict(_MANAGED)})

    assert remove_settings_status_line(tmp_path, {"file": _SETTINGS, "seeded": True}) == {
        "removed": False
    }
    assert _read_settings(tmp_path)["statusLine"] == _MANAGED


def test_preview_reports_the_seed_without_writing(tmp_path: Path) -> None:
    _write_settings(tmp_path, {"hooks": {}})

    result = preview_settings_status_line(tmp_path, _MANAGED)

    assert result["would_change"]
    assert "statusLine" not in _read_settings(tmp_path)


def test_a_malformed_managed_region_fails_loudly(tmp_path: Path) -> None:
    with pytest.raises(ProjectInstallError):
        apply_settings_status_line(tmp_path, {"type": "command"})
    with pytest.raises(ProjectInstallError):
        apply_settings_status_line(tmp_path, {"command": "x", "type": "inline"})


def test_no_managed_region_is_a_no_op(tmp_path: Path) -> None:
    record, report = apply_settings_status_line(tmp_path, None)

    assert record == {}
    assert not report["changed"]


def test_a_team_status_line_is_never_overridden_locally(tmp_path: Path) -> None:
    """The local file outranks the team's, so a team line blocks the seed."""
    theirs = {"type": "command", "command": "team-statusline.sh"}
    team = tmp_path / _TEAM
    team.parent.mkdir(parents=True)
    team.write_text(json.dumps({"statusLine": theirs}), encoding="utf-8")

    record, report = apply_settings_status_line(tmp_path, _MANAGED)

    assert record == {"file": _SETTINGS, "seeded": False}
    assert not report["changed"]
    assert not (tmp_path / _SETTINGS).exists()
    assert "unattested" in report["actions"][0]
    assert not preview_settings_status_line(tmp_path, _MANAGED)["would_change"]


def test_a_record_of_the_tracked_file_owns_nothing_locally(tmp_path: Path) -> None:
    """Records from before the move describe .claude/settings.json, which install never edits."""
    team = tmp_path / _TEAM
    team.parent.mkdir(parents=True)
    team.write_text(json.dumps({"statusLine": dict(_MANAGED)}), encoding="utf-8")
    record, _ = apply_settings_status_line(tmp_path, _MANAGED, {"seeded": True})
    assert record == {"file": _SETTINGS, "seeded": False}
    assert json.loads(team.read_text(encoding="utf-8")) == {"statusLine": _MANAGED}
    assert remove_settings_status_line(tmp_path, {"seeded": True}) == {"removed": False}
