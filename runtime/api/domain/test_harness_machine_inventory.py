"""Codex machine inventory requires exact normalized trust of its machine hooks."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from yoke_cli.project_install.harness_inventory import (
    collect_harness_inventory as collect_cli_inventory,
    collect_pack_prerequisite_inventory as collect_cli_pack_prerequisites,
)
from yoke_contracts.codex_hook_trust import normalized_codex_hook_hashes
from yoke_contracts.codex_hook_trust_toml import append_hook_entries
from yoke_contracts.harness_folder_trust import codex_path_spellings


COLLECTORS = (collect_cli_inventory,)
PACK_COLLECTORS = (
    collect_cli_pack_prerequisites,
)


def _payload(command: str = "echo hello") -> dict:
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [{"type": "command", "command": command}],
                }
            ]
        }
    }


def _write_hooks(home: Path, payload: object) -> Path:
    """Write the machine hooks file in the Codex home."""
    hooks = home / "hooks.json"
    hooks.parent.mkdir(parents=True, exist_ok=True)
    hooks.write_text(json.dumps(payload), encoding="utf-8")
    return hooks


def _write_config(home: Path, hooks: Path, trusted: dict[str, str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    # The product's writer escapes the path key (Windows backslashes included).
    text = ""
    for spelling in codex_path_spellings(hooks):
        text = append_hook_entries(text, Path(spelling), trusted)
    (home / "config.toml").write_text(text, encoding="utf-8")


def _report(collector, checkout: Path) -> dict:
    return {row["harness_id"]: row for row in collector(checkout)}["codex"]


@pytest.fixture(params=COLLECTORS, ids=("cli",))
def collector(request):
    return request.param


def test_normalized_hash_matches_codex_handler_identity() -> None:
    assert normalized_codex_hook_hashes(_payload()) == {
        "pre_tool_use:0:0": (
            "sha256:0db5a87976e34500eb1936b70b9d77f3e711825aa7f3a688eb4bbb0aeb07c0e7"
        )
    }


def test_every_matching_handler_is_approved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    hooks = _write_hooks(tmp_path / "codex-home", payload)
    home = tmp_path / "codex-home"
    _write_config(home, hooks, normalized_codex_hook_hashes(payload) or {})
    monkeypatch.setenv("CODEX_HOME", str(home))

    report = _report(collector, checkout)

    assert report["glue_malformed"] is False
    assert report["approval_state"] == "approved"


def test_modified_handler_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    hooks = _write_hooks(tmp_path / "codex-home", payload)
    home = tmp_path / "codex-home"
    _write_config(home, hooks, normalized_codex_hook_hashes(payload) or {})
    _write_hooks(tmp_path / "codex-home", _payload("echo modified"))
    monkeypatch.setenv("CODEX_HOME", str(home))

    assert _report(collector, checkout)["approval_state"] == "unapproved"


def test_missing_trust_entry_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    hooks = _write_hooks(tmp_path / "codex-home", _payload())
    home = tmp_path / "codex-home"
    _write_config(home, hooks, {})
    monkeypatch.setenv("CODEX_HOME", str(home))

    assert _report(collector, checkout)["approval_state"] == "unapproved"


def test_added_handler_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    hooks = _write_hooks(tmp_path / "codex-home", payload)
    home = tmp_path / "codex-home"
    _write_config(home, hooks, normalized_codex_hook_hashes(payload) or {})
    expanded = deepcopy(payload)
    expanded["hooks"]["PreToolUse"][0]["hooks"].append(
        {"type": "command", "command": "echo second"}
    )
    _write_hooks(tmp_path / "codex-home", expanded)
    monkeypatch.setenv("CODEX_HOME", str(home))

    assert _report(collector, checkout)["approval_state"] == "unapproved"


def test_malformed_handler_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    payload["hooks"]["PreToolUse"][0]["hooks"][0].pop("command")
    hooks = _write_hooks(tmp_path / "codex-home", payload)
    home = tmp_path / "codex-home"
    _write_config(home, hooks, {"pre_tool_use:0:0": "sha256:old"})
    monkeypatch.setenv("CODEX_HOME", str(home))

    report = _report(collector, checkout)

    assert report["glue_malformed"] is True
    assert report["approval_state"] == "unapproved"


def test_stale_trust_entry_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    hooks = _write_hooks(tmp_path / "codex-home", payload)
    trusted = normalized_codex_hook_hashes(payload) or {}
    trusted["stop:9:9"] = "sha256:stale"
    home = tmp_path / "codex-home"
    _write_config(home, hooks, trusted)
    monkeypatch.setenv("CODEX_HOME", str(home))

    assert _report(collector, checkout)["approval_state"] == "unapproved"


def test_trust_for_another_literal_path_is_unapproved(
    collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    checkout = tmp_path / "project"
    payload = _payload()
    _write_hooks(tmp_path / "codex-home", payload)
    other_hooks = tmp_path / "other" / ".codex" / "hooks.json"
    home = tmp_path / "codex-home"
    _write_config(home, other_hooks, normalized_codex_hook_hashes(payload) or {})
    monkeypatch.setenv("CODEX_HOME", str(home))

    assert _report(collector, checkout)["approval_state"] == "unapproved"


@pytest.mark.parametrize("pack_collector", PACK_COLLECTORS, ids=("cli",))
def test_machine_inventory_reports_an_installed_pack_missing_its_tool(
    pack_collector,
    monkeypatch,
    tmp_path: Path,
) -> None:
    from yoke_cli.packs import prerequisites

    checkout = tmp_path / "project"
    receipt = checkout / ".yoke" / "packs.json"
    receipt.parent.mkdir(parents=True)
    receipt.write_text(
        json.dumps(
            {
                "schema": 4,
                "project_id": 7,
                "project_slug": "sample",
                "packs": {
                    "container-runtime": {
                        "version": "1.0.0",
                        "content_digest": "a" * 64,
                        "render_values": {},
                        "prerequisites": [
                            {
                                "tool": "docker",
                                "minimum_version": "20.10.0",
                                "probe": {
                                    "executable": "docker",
                                    "version_args": ["--version"],
                                },
                                "install": {
                                    "darwin": "brew install --cask docker",
                                    "linux": "install docker on linux",
                                    "windows": "winget install Docker.DockerDesktop",
                                },
                            }
                        ],
                        "source": {"kind": "served"},
                        "files": {},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(prerequisites, "_WHICH", lambda executable: None)
    monkeypatch.setattr(prerequisites, "_SYSTEM", lambda: "Darwin")

    [row] = pack_collector(checkout)

    assert row["pack"] == "container-runtime"
    assert row["tool"] == "docker"
    assert row["code"] == "pack-prerequisite-missing"
    assert row["install_recipe"] == "brew install --cask docker"


@pytest.mark.windows_only(reason="Native Windows has two literal keys for checkout hooks")
def test_inventory_needs_both_drive_spellings(monkeypatch, tmp_path):
    payload = _payload()
    checkout = tmp_path / "project"
    home = tmp_path / "codex-home"
    hooks = _write_hooks(home, payload)
    monkeypatch.setenv("CODEX_HOME", str(home))
    hashes = normalized_codex_hook_hashes(payload)
    upper, _ = codex_path_spellings(hooks)
    (home / "config.toml").write_text(append_hook_entries("", Path(upper), hashes))

    assert _report(collect_cli_inventory, checkout)["approval_state"] == "unapproved"
    _write_config(home, hooks, hashes)
    assert _report(collect_cli_inventory, checkout)["approval_state"] == "approved"
