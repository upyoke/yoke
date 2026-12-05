"""Git checkout identity and registration for project install."""

import json
import subprocess
from pathlib import Path

from runtime.api.fixtures.machine_config_test import select_machine_config_file

import pytest

from yoke_cli.config import writer
from yoke_cli.project_install import runner
from yoke_contracts.machine_config.checkout import main_checkout
from yoke_contracts.machine_config.schema_projects import project_entry_for_checkout


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True, encoding="utf-8"
    )


@pytest.fixture
def checkout(tmp_path):
    root = tmp_path / "main café"
    root.mkdir()
    _git(root, "init")
    (root / "README.md").write_text("project\n", encoding="utf-8", newline="\n")
    _git(root, "add", ".")
    _git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "Initial",
    )
    return root


def _config(tmp_path, monkeypatch, entries):
    monkeypatch.delenv("YOKE_ENV", raising=False)
    (tmp_path / "api.token").write_text("test-token\n", encoding="utf-8", newline="\n")
    cfg = tmp_path / "config.json"
    select_machine_config_file(monkeypatch, cfg)
    cfg.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active_env": "prod",
                "connections": {
                    "prod": {
                        "transport": "https",
                        "api_url": "https://example.test",
                        "credential_source": {
                            "kind": "token_file",
                            "path": str(tmp_path / "api.token"),
                        },
                    }
                },
                "connection_projects": {"prod": entries},
            }
        ), encoding="utf-8", newline="\n"
    )
    return cfg


def test_install_refuses_displacing_an_unrelated_checkout(tmp_path, monkeypatch):
    original = tmp_path / "original"
    original.mkdir()
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    cfg = _config(
        tmp_path,
        monkeypatch,
        [{"checkout": str(original), "project_id": 7}],
    )
    before = cfg.read_bytes()
    with pytest.raises(
        writer.MachineConfigWriteError, match="project register --reassign"
    ):
        runner._register_in_machine_config(incoming, 7, cfg, True)
    assert cfg.read_bytes() == before


def test_git_identity_failure_refuses_before_routing(checkout, monkeypatch):
    from yoke_contracts.machine_config import checkout as identity
    from yoke_contracts.machine_config.schema_connections import (
        MachineConfigContractError,
    )

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 10)

    monkeypatch.setattr(identity.subprocess, "run", timeout)
    with pytest.raises(
        MachineConfigContractError,
        match="checkout_identity_unavailable.*repair Git access",
    ):
        main_checkout(checkout)

