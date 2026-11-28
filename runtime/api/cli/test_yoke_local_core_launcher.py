from __future__ import annotations

from runtime.api.cli.yoke_local_core_launcher_test_support import (
    FakeRunner as FakeRunner,
    TOKEN as TOKEN,
)


import json
from pathlib import Path

from yoke_cli import main as yoke_cli_main
from yoke_cli import operation_inventory as op_inventory
from yoke_cli import product_boundary_inventory as boundary_inventory
from yoke_cli.local_core.launcher import LocalCoreLauncher
from yoke_cli.local_core.checkout_build import identity


REPO_ROOT = Path(__file__).resolve().parents[3]


def test_top_level_help_lists_core_commands(capsys) -> None:
    rc = yoke_cli_main.main(["core", "--help"])

    assert rc == 0
    out = capsys.readouterr().out
    assert "yoke core build" in out
    assert "yoke core status" in out


def test_operation_inventory_marks_core_launcher_as_permanent_tool_shaped() -> None:
    for verb in ("build", "start", "status", "logs", "stop", "upgrade"):
        entry = op_inventory.lookup(f"yoke core {verb}")
        assert entry is not None
        assert entry.status == op_inventory.PERMANENT
        assert entry.reason == op_inventory.REASON_TOOL_SHAPED


def test_product_boundary_inventory_keeps_core_launcher_product_side() -> None:
    rows = {
        row.command_helper: row
        for row in boundary_inventory.generate_inventory(repo_root=REPO_ROOT)
    }

    row = rows["yoke core status"]
    assert row.disposition == boundary_inventory.PRODUCT_CLIENT
    assert row.function_id is None
    assert row.import_edges == ()
    assert "no yoke-core import" in row.expected_refusal_shape


def test_status_json_reports_missing_runtime_and_machine_state(tmp_path: Path) -> None:
    launcher = LocalCoreLauncher(
        runner=FakeRunner(docker_rc=127),
        machine_home=str(tmp_path / "machine-home"),
        system="linux",
    )

    payload = launcher.status()

    assert payload["ok"] is False
    assert payload["installed"] is False
    assert payload["running"] is False
    assert payload["api"]["url"] == "http://127.0.0.1:8765"
    assert payload["runtime"]["docker"]["status"] == "missing"
    assert payload["state_dir"] == str(tmp_path / "machine-home" / "local-core")
    assert _issue_codes(payload) >= {"docker_missing", "local_core_not_installed"}


def test_build_dry_run_plans_without_writing_machine_state(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("yoke_cli.local_core.docker_plan.port_free", lambda _port: True)
    machine_home = tmp_path / "machine-home"
    launcher = LocalCoreLauncher(
        runner=FakeRunner(),
        machine_home=str(machine_home),
        system="linux",
    )

    payload = launcher.build(
        checkout_path=str(REPO_ROOT),
        image="example/yoke-core:test",
        api_port=19001,
        postgres_port=19032,
        dry_run=True,
    )

    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert [
        "docker",
        "build",
        "--build-arg",
        f"YOKE_BUILD_SHA={identity(str(REPO_ROOT))[0]}",
        "--build-arg",
        f"YOKE_ENGINE_VERSION={identity(str(REPO_ROOT))[1]}",
        "-t",
        "example/yoke-core:test",
        str(REPO_ROOT),
    ] in payload["plan"]
    assert not any(cmd[:2] == ["docker", "pull"] for cmd in payload["plan"])
    assert not (machine_home / "local-core" / "state.json").exists()


def test_start_builds_from_checkout_and_writes_config_without_leaking_token(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("yoke_cli.local_core.docker_plan.port_free", lambda _port: True)
    machine_home = tmp_path / "machine-home"
    config_path = machine_home / "config.json"
    launcher = LocalCoreLauncher(
        runner=FakeRunner(),
        machine_home=str(machine_home),
        system="linux",
    )

    payload = launcher.start(
        from_checkout=str(REPO_ROOT),
        image="example/yoke-core:test",
        build=True,
        api_port=19001,
        postgres_port=19032,
        config_path=str(config_path),
        admin_name="Ada Lovelace",
    )

    assert payload["ok"] is True
    assert payload["installed"] is True
    assert TOKEN not in json.dumps(payload)
    state_path = machine_home / "local-core" / "state.json"
    assert state_path.is_file()
    state_payload = json.loads(state_path.read_text(encoding="utf-8"))
    assert state_payload["api_url"] == "http://127.0.0.1:19001"
    assert state_payload["image"] == "example/yoke-core:test"

    config_payload = json.loads(config_path.read_text(encoding="utf-8"))
    connection = config_payload["connections"]["local-core"]
    assert connection["transport"] == "https"
    assert connection["api_url"] == "http://127.0.0.1:19001"
    assert connection["protected"] is False
    secret_path = Path(connection["credential_source"]["path"])
    assert secret_path == machine_home / "secrets" / "local-core.token"
    assert secret_path.read_text(encoding="utf-8") == TOKEN + "\n"
    assert TOKEN not in config_path.read_text(encoding="utf-8")


def test_start_requires_explicit_image_or_checkout_build(tmp_path: Path) -> None:
    launcher = LocalCoreLauncher(
        runner=FakeRunner(),
        machine_home=str(tmp_path / "machine-home"),
        system="linux",
    )

    payload = launcher.start(dry_run=True)

    assert payload["ok"] is False
    assert payload["image"] is None
    assert payload["plan"] == []
    assert "local_core_image_required" in _issue_codes(payload)
    assert not any("ghcr.io" in " ".join(cmd) for cmd in payload["plan"])


def _issue_codes(payload: dict[str, object]) -> set[str]:
    return {
        str(issue.get("code") or "")
        for issue in payload.get("issues") or []
        if isinstance(issue, dict)
    }
