"""The relay's periodic cursor-agent probes keep Cursor's config owner-only.

cursor-agent replaces its config with default permissions on every run, and
the relay runs it about once a minute for model lists and the plan tier.
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path
import subprocess

import pytest

from yoke_contracts import owner_private_path
from yoke_contracts.harness_cli_manifest import harness_cli_manifest
from yoke_harness import session_relay_native_models as native_models
from yoke_harness import session_relay_plan_limits as plan_limits


@pytest.fixture
def private_config(monkeypatch, tmp_path: Path):
    config = tmp_path / "cli-config.json"
    config.write_text("{}", encoding="utf-8")
    config.chmod(0o600)
    cursor = dataclasses.replace(harness_cli_manifest("cursor"), private_config_files=(str(config),))
    for module in (native_models, plan_limits):
        monkeypatch.setattr(module, "harness_cli_manifest", lambda _harness: cursor)
        monkeypatch.setattr(module, "resolve_native_cli", lambda _name: "/bin/cursor-agent")
    return config


def _cursor_run(config: Path, stdout: str):
    def run(argv, **_kwargs):
        replacement = config.with_name(config.name + ".new")
        replacement.write_text('{"hints": true}', encoding="utf-8")
        replacement.chmod(0o644)
        os.replace(replacement, config)
        return subprocess.CompletedProcess(argv, 0, stdout, "")
    return run


@pytest.mark.posix_only(reason="POSIX mode bits do not model DACLs")
def test_model_listing_keeps_the_config_private(monkeypatch, private_config: Path) -> None:
    monkeypatch.setattr(native_models.subprocess, "run", _cursor_run(private_config, ""))

    native_models.probe_cursor_cli_models(observed_at="2026-11-29T13:00:00Z")

    assert owner_private_path.is_owner_private_file(private_config)
    assert json.loads(private_config.read_text(encoding="utf-8")) == {"hints": True}


@pytest.mark.posix_only(reason="POSIX mode bits do not model DACLs")
def test_plan_tier_read_keeps_the_config_private(monkeypatch, private_config: Path) -> None:
    about = json.dumps({"subscriptionTier": "Pro"})
    monkeypatch.setattr(plan_limits.subprocess, "run", _cursor_run(private_config, about))

    assert plan_limits._cursor_tier_from_cli() == {"planName": "Pro"}
    assert owner_private_path.is_owner_private_file(private_config)


@pytest.mark.posix_only(reason="POSIX mode bits do not model DACLs")
def test_plan_tier_names_a_failed_restore_in_the_relay_log(
    monkeypatch, private_config: Path, caplog,
) -> None:
    rewrite = _cursor_run(private_config, "{}")

    def rewrite_then_refuse_chmod(argv, **kwargs):
        completed = rewrite(argv, **kwargs)
        monkeypatch.setattr(owner_private_path.os, "chmod", _refuse)
        return completed

    monkeypatch.setattr(plan_limits.subprocess, "run", rewrite_then_refuse_chmod)

    assert plan_limits._cursor_tier_from_cli() == {}
    monkeypatch.undo()
    assert "owner_private_restore_failed" in caplog.text


def _refuse(*_args, **_kwargs):
    raise PermissionError("denied")
