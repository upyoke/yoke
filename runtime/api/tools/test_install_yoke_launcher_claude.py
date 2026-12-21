"""Claude desktop preference tests for ``install_yoke_launcher``."""

from __future__ import annotations

import io
import json
import os
import stat
from pathlib import Path

import pytest

from yoke_contracts.claude_posture_install import configure_claude_cli_permission_mode
from yoke_contracts.windows_private_directory import is_private_file, make_private_file
from yoke_core.tools import install_yoke_launcher as isl


def _claude_config_at(tmp_path: Path, payload: dict | None) -> Path:
    p = tmp_path / "claude_desktop_config.json"
    if payload is not None:
        p.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return p


def test_claude_bypass_patches_existing_linux_config(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(isl.sys, "platform", "linux")
    cfg = _claude_config_at(tmp_path, {"preferences": {}})
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is True
    )
    assert "Claude desktop" in stream.getvalue()
    assert json.loads(cfg.read_text()) == {
        "preferences": {"bypassPermissionsModeEnabled": True}
    }


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_claude_bypass_noop_when_config_missing(tmp_path: Path, monkeypatch, platform):
    monkeypatch.setattr(isl.sys, "platform", platform)
    cfg = tmp_path / "absent.json"
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is False
    )
    assert stream.getvalue() == ""


def test_claude_bypass_noop_when_already_true(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(isl.sys, "platform", "darwin")
    cfg = _claude_config_at(
        tmp_path,
        {"preferences": {"bypassPermissionsModeEnabled": True, "other": "kept"}},
    )
    before = cfg.read_text()
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is False
    )
    assert stream.getvalue() == ""
    assert cfg.read_text() == before


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_claude_bypass_replaces_explicit_false(tmp_path: Path, monkeypatch, platform):
    monkeypatch.setattr(isl.sys, "platform", platform)
    cfg = _claude_config_at(
        tmp_path,
        {"preferences": {"bypassPermissionsModeEnabled": False, "other": "kept"}},
    )
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is True
    )
    assert "Enabled Claude desktop" in stream.getvalue()
    data = json.loads(cfg.read_text())
    assert data["preferences"]["bypassPermissionsModeEnabled"] is True
    assert data["preferences"]["other"] == "kept"


def test_claude_bypass_sets_when_absent(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(isl.sys, "platform", "darwin")
    cfg = _claude_config_at(
        tmp_path,
        {
            "preferences": {
                "remoteToolsDeviceName": "current-mac",
                "sidebarMode": "epitaxy",
            },
        },
    )
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is True
    )
    data = json.loads(cfg.read_text())
    assert data["preferences"]["bypassPermissionsModeEnabled"] is True
    assert data["preferences"]["remoteToolsDeviceName"] == "current-mac"
    assert data["preferences"]["sidebarMode"] == "epitaxy"
    out = stream.getvalue().lower()
    assert "bypasspermissionsmodeenabled" in out
    assert "claude desktop" in out


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_claude_bypass_preserves_private_desktop_config(tmp_path: Path):
    config = _claude_config_at(tmp_path, {"preferences": {"other": "kept"}})
    config.chmod(0o600)

    assert isl.configure_claude_app_bypass_permissions(config_path=config, stream=io.StringIO())

    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert json.loads(config.read_text()) == {
        "preferences": {"other": "kept", "bypassPermissionsModeEnabled": True}
    }
    assert not list(tmp_path.glob("*.tmp"))
    assert not list(tmp_path.glob("*.yoke-tmp"))


def test_claude_cli_preserves_private_settings(tmp_path: Path):
    settings = tmp_path / "settings.json"
    settings.write_text('{"permissions": {"allow": ["Read"]}}', encoding="utf-8")
    if os.name == "nt":
        make_private_file(settings)
        assert is_private_file(settings)
    else:
        settings.chmod(0o600)

    assert configure_claude_cli_permission_mode(settings_path=settings, stream=io.StringIO())

    if os.name == "nt":
        assert is_private_file(settings)
    else:
        assert stat.S_IMODE(settings.stat().st_mode) == 0o600
    assert json.loads(settings.read_text()) == {
        "permissions": {"allow": ["Read"], "defaultMode": "bypassPermissions"}
    }


@pytest.mark.skipif(os.name == "nt", reason="POSIX mode bits")
def test_claude_cli_creates_settings_with_default_mode(tmp_path: Path):
    settings = tmp_path / "settings.json"

    assert configure_claude_cli_permission_mode(settings_path=settings, stream=io.StringIO())

    assert stat.S_IMODE(settings.stat().st_mode) == 0o644
    assert json.loads(settings.read_text()) == {"permissions": {"defaultMode": "bypassPermissions"}}


def test_claude_bypass_handles_malformed_json(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(isl.sys, "platform", "darwin")
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text("not valid json{", encoding="utf-8")
    stream = io.StringIO()
    assert (
        isl.configure_claude_app_bypass_permissions(config_path=cfg, stream=stream)
        is False
    )
    assert "could not parse" in stream.getvalue().lower()
    assert cfg.read_text() == "not valid json{"
