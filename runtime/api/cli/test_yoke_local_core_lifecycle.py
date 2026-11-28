"""``yoke core`` start/stop recovery: readiness, ownership, first admin, stop."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yoke_cli.local_core import docker_plan as dp
from yoke_cli.local_core import state
from yoke_cli.local_core.launcher import LocalCoreLauncher

from runtime.api.cli.yoke_local_core_launcher_test_support import FakeRunner

IMAGE = "example/yoke-core:test"
ADMIN = "Ada Lovelace"
API_PORT = 19001
PG_PORT = 19032


@pytest.fixture
def free_ports(monkeypatch) -> set[int]:
    busy: set[int] = set()
    monkeypatch.setattr(
        "yoke_cli.local_core.docker_plan.port_free", lambda port: port not in busy
    )
    return busy


def _launcher(tmp_path: Path, runner: FakeRunner) -> LocalCoreLauncher:
    return LocalCoreLauncher(
        runner=runner,
        machine_home=str(tmp_path / "machine-home"),
        system="linux",
        sleep=lambda _seconds: None,
    )


def _start(launcher: LocalCoreLauncher, tmp_path: Path, **kwargs):
    return launcher.start(
        image=IMAGE,
        api_port=API_PORT,
        postgres_port=PG_PORT,
        config_path=str(tmp_path / "machine-home" / "config.json"),
        **kwargs,
    )


def _codes(payload) -> set[str]:
    return {issue["code"] for issue in payload.get("issues") or []}


def _index(calls, marker: str) -> int:
    return next(i for i, call in enumerate(calls) if marker in call)


def test_clean_start_waits_for_postgres_then_mints_before_the_api_boots(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner(not_ready_probes=3)
    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert payload["ok"] is True, payload
    calls = runner.calls
    db_run = next(i for i, c in enumerate(calls) if dp.DB_CONTAINER in c and "-d" in c)
    probes = [i for i, c in enumerate(calls) if "pg_isready" in c]
    bootstrap = _index(calls, "yoke_core.domain.environment_bootstrap")
    token = _index(calls, "yoke_core.domain.api_tokens_cli")
    api = _index(calls, "yoke_core.api.server_entrypoint")
    assert len(probes) == 4
    assert db_run < probes[0] and probes[-1] < bootstrap < token < api
    token_call = calls[token]
    assert token_call[token_call.index("--actor-name") + 1] == ADMIN
    assert "--project" not in token_call
    env = state.read_env_file(str(tmp_path / "machine-home"))
    assert env["YOKE_ADMIN_NAME"] == ADMIN
    assert env["YOKE_LOCAL_HUMAN_NAME"] == ADMIN
    assert not any(c[:3] == ("docker", "rm", "-f") for c in calls)


def test_start_reports_ok_only_once_the_api_health_check_passes(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner(api_states=["true starting", "true starting"])
    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert payload["ok"] is True, payload
    assert payload["healthy"] is True


def test_api_that_exits_during_startup_is_named_and_recorded(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner(api_states=["true starting", "false unhealthy"])
    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert payload["ok"] is False
    assert _codes(payload) == {"api_container_exited"}
    assert "yoke core logs" in payload["issues"][0]["guidance"]
    saved = state.load_state(str(tmp_path / "machine-home"))
    assert saved["last_action"] == "start_failed"
    assert not (tmp_path / "machine-home" / "config.json").exists()


def test_start_refuses_without_a_first_admin_name(tmp_path: Path, free_ports) -> None:
    runner = FakeRunner()
    payload = _start(_launcher(tmp_path, runner), tmp_path)

    assert payload["ok"] is False
    assert "first_admin_name_missing" in _codes(payload)
    assert "YOKE_ADMIN_NAME" in json.dumps(payload["issues"])
    assert not any(c[:3] == ("docker", "run", "-d") for c in runner.calls)


@pytest.mark.parametrize("bad", ["", "   ", "a$b"])
def test_start_refuses_a_name_the_env_file_cannot_carry(
    tmp_path: Path, free_ports, bad: str
) -> None:
    payload = _start(_launcher(tmp_path, FakeRunner()), tmp_path, admin_name=bad)

    assert "first_admin_name_missing" in _codes(payload)


def test_postgres_timeout_names_the_wait_and_keeps_the_volume(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner(not_ready_probes=10_000)
    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert payload["ok"] is False
    assert _codes(payload) == {"postgres_not_ready"}
    detail = payload["issues"][0]
    assert "no response" in detail["message"]
    assert "yoke core logs" in detail["guidance"]
    assert not any("environment_bootstrap" in " ".join(c) for c in runner.calls)
    saved = state.load_state(str(tmp_path / "machine-home"))
    assert saved["last_action"] == "start_failed"


def test_failed_bootstrap_retry_reclaims_only_its_own_containers_and_port(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner(bootstrap_rcs=[1])
    launcher = _launcher(tmp_path, runner)
    first = _start(launcher, tmp_path, admin_name=ADMIN)
    assert first["ok"] is False
    assert _codes(first) == {"container_command_failed"}
    assert dp.DB_CONTAINER in runner.containers
    free_ports.add(PG_PORT)  # the leftover Postgres container still holds it

    retry = _start(launcher, tmp_path)  # the kept name serves the retry

    assert retry["ok"] is True, retry
    assert ("docker", "rm", "-f", dp.DB_CONTAINER) in runner.calls
    assert runner.volumes == {dp.DB_VOLUME}
    assert not any(c[:3] == ("docker", "volume", "rm") for c in runner.calls)


def test_foreign_port_holder_is_refused_without_touching_containers(
    tmp_path: Path, free_ports
) -> None:
    free_ports.add(PG_PORT)
    runner = FakeRunner()
    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert payload["ok"] is False
    assert _codes(payload) == {"port_conflict"}
    assert "does not own" in payload["issues"][0]["message"]
    assert not any(
        c[:3] in {("docker", "rm", "-f"), ("docker", "run", "-d")} for c in runner.calls
    )


def test_owned_container_on_another_port_does_not_excuse_a_foreign_holder(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner()
    runner.add_container(dp.DB_CONTAINER, ports=[PG_PORT + 1])
    free_ports.add(PG_PORT)

    payload = _start(_launcher(tmp_path, runner), tmp_path, admin_name=ADMIN)

    assert _codes(payload) == {"port_conflict"}
    assert dp.DB_CONTAINER in runner.containers


def test_unlabeled_container_with_the_launcher_name_is_refused(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner()
    runner.add_container(dp.DB_CONTAINER, labeled=False, ports=[PG_PORT])
    free_ports.add(PG_PORT)
    launcher = _launcher(tmp_path, runner)

    started = _start(launcher, tmp_path, admin_name=ADMIN)
    stopped = launcher.stop()

    for payload in (started, stopped):
        assert payload["ok"] is False
        assert "container_not_owned" in _codes(payload)
    assert dp.DB_CONTAINER in runner.containers
    assert not any(c[:3] == ("docker", "rm", "-f") for c in runner.calls)


def test_stop_after_start_is_idempotent_and_keeps_the_volume(
    tmp_path: Path, free_ports
) -> None:
    runner = FakeRunner()
    launcher = _launcher(tmp_path, runner)
    assert _start(launcher, tmp_path, admin_name=ADMIN)["ok"] is True

    first = launcher.stop()
    second = launcher.stop()

    assert first["ok"] is True and second["ok"] is True
    assert first["plan"] == [["docker", "rm", "-f", dp.API_CONTAINER, dp.DB_CONTAINER]]
    assert second["plan"] == []
    assert runner.containers == {}
    assert runner.volumes == {dp.DB_VOLUME}
    assert state.load_state(str(tmp_path / "machine-home"))["last_action"] == "stop"
