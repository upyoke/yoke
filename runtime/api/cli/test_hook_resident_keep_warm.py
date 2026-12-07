"""The standing relay keeps this machine's hook resident warm."""

from __future__ import annotations

import os
import threading
import time

import json

import pytest

from runtime.api.cli.hook_transport_test_support import resident_test_paths
from yoke_cli import hook_resident_keepwarm as keepwarm
from yoke_cli.commands.adapters import session_control_relay as relay
from yoke_cli import hook_resident_start
from yoke_contracts import hook_resident_health
from yoke_contracts.hook_evaluator_protocol import RESIDENT_IDLE_TIMEOUT_SECONDS
from yoke_contracts.machine_config import reader as machine_config
from yoke_harness import session_relay_daemon
from yoke_harness.hook_resident_probe import receive_request


def _registered(monkeypatch, checkouts, *, hook_cli: str = "1.0.test") -> None:
    """A native-Windows relay whose build is the one hooks run, unless told otherwise."""
    from yoke_contracts import engine_version

    monkeypatch.setattr(
        machine_config, "all_registered_checkouts", lambda **_kw: list(checkouts)
    )
    monkeypatch.setattr(keepwarm, "_platform_keeps_warm", lambda: True)
    monkeypatch.setattr(engine_version, "installed_engine_version", lambda: "1.0.test")
    monkeypatch.setattr(keepwarm, "_installed_hook_cli_version", lambda *_a: hook_cli)


def _record_starts(monkeypatch) -> list:
    started: list = []
    monkeypatch.setattr(
        hook_resident_start, "_start_resident", lambda *args: started.append(args)
    )
    return started


def test_refresh_runs_at_most_once_per_interval_well_inside_the_idle_window() -> None:
    now = [0.0]
    calls: list[float] = []
    step = keepwarm.ResidentKeepWarm(
        refresh=lambda: calls.append(now[0]) or keepwarm.WARM, clock=lambda: now[0]
    )
    while now[0] < RESIDENT_IDLE_TIMEOUT_SECONDS * 3:
        step()
        now[0] += 0.5  # the relay's idle tick
    gaps = [later - earlier for earlier, later in zip(calls, calls[1:])]
    assert gaps and max(gaps) <= RESIDENT_IDLE_TIMEOUT_SECONDS / 2
    assert min(gaps) >= keepwarm.REFRESH_INTERVAL_SECONDS


def test_no_registered_project_means_no_resident(monkeypatch) -> None:
    _registered(monkeypatch, [])
    started = _record_starts(monkeypatch)
    assert keepwarm.keep_resident_warm() == keepwarm.NO_PROJECT
    assert started == []


def test_an_absent_resident_is_started_through_the_shared_start_lock(
    monkeypatch, tmp_path
) -> None:
    _registered(monkeypatch, [tmp_path])
    started = _record_starts(monkeypatch)
    monkeypatch.setattr(
        hook_resident_health,
        "resident_revision_problem",
        lambda *_a: "YOKE_HOOK_RESIDENT_UNREACHABLE: FileNotFoundError",
    )
    with resident_test_paths(monkeypatch) as paths:
        assert keepwarm.keep_resident_warm() == keepwarm.STARTED
    assert len(started) == 1 and started[0][0] == paths


def test_a_resident_of_another_build_is_left_to_retire(monkeypatch, tmp_path) -> None:
    _registered(monkeypatch, [tmp_path])
    started = _record_starts(monkeypatch)
    monkeypatch.setattr(
        hook_resident_health,
        "resident_revision_problem",
        lambda *_a: "YOKE_HOOK_VERSION_MISMATCH: loaded old, installed new",
    )
    with resident_test_paths(monkeypatch):
        assert keepwarm.keep_resident_warm() == keepwarm.OTHER_BUILD
    assert started == []


def test_off_native_windows_the_resident_keeps_retiring_at_idle(
    monkeypatch, tmp_path
) -> None:
    _registered(monkeypatch, [tmp_path])
    monkeypatch.setattr(keepwarm, "_platform_keeps_warm", lambda: False)
    started = _record_starts(monkeypatch)
    assert keepwarm.keep_resident_warm() == keepwarm.OFF_PLATFORM
    assert started == []


@pytest.mark.parametrize("hook_cli", ["0.9.other", ""])
def test_a_relay_whose_build_is_not_the_hook_cli_never_starts_a_resident(
    monkeypatch, tmp_path, hook_cli
) -> None:
    """A pinned or source-built relay would start a resident hooks then restart cold."""
    _registered(monkeypatch, [tmp_path], hook_cli=hook_cli)
    started = _record_starts(monkeypatch)
    monkeypatch.setattr(
        hook_resident_health,
        "resident_revision_problem",
        lambda *_a: "YOKE_HOOK_RESIDENT_UNREACHABLE: FileNotFoundError",
    )
    assert keepwarm.keep_resident_warm() == keepwarm.BUILD_SKEW
    assert started == []


def _installed_launcher(monkeypatch, tmp_path):
    """The installed operator launcher at the tool location the relay reads."""
    from yoke_cli.config.cli_release_runtime import operator_launcher_path
    from yoke_contracts import shell_path_state

    monkeypatch.setattr(shell_path_state, "tool_bin_dir", lambda *_a: str(tmp_path))
    launcher = operator_launcher_path(tmp_path)
    launcher.write_text("launcher", encoding="utf-8")
    return launcher


def test_the_installed_launcher_is_probed_without_path_or_relay_python_state(
    monkeypatch, tmp_path
) -> None:
    """The relay's PATH may be a stale logon PATH; its Python state would lie."""
    import subprocess

    from yoke_contracts.machine_config import relay_instance

    launcher = _installed_launcher(monkeypatch, tmp_path)
    monkeypatch.setenv("PATH", "")
    stripped = {"STRIPPED": "1"}
    monkeypatch.setattr(relay_instance, "strip_relay_owned_python_state", lambda: stripped)
    calls: list = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs.get("env")))
        return subprocess.CompletedProcess(argv, 0, stdout="1.0.test\n", stderr="")

    monkeypatch.setattr(keepwarm.subprocess, "run", run)
    monkeypatch.setattr(keepwarm, "_VERSION_CACHE", {})

    assert keepwarm._installed_hook_cli_version("1.0.test") == "1.0.test"
    assert calls == [([str(launcher), "--version"], stripped)]


def test_the_hook_cli_version_is_probed_once_per_launcher_and_relay_build(
    monkeypatch, tmp_path
) -> None:
    import subprocess

    launcher = _installed_launcher(monkeypatch, tmp_path)
    spawned: list = []

    def run(argv, **kwargs):
        spawned.append(argv)
        assert kwargs["timeout"] <= 5
        return subprocess.CompletedProcess(argv, 0, stdout="1.0.test\n", stderr="")

    monkeypatch.setattr(keepwarm.subprocess, "run", run)
    monkeypatch.setattr(keepwarm, "_VERSION_CACHE", {})

    assert keepwarm._installed_hook_cli_version("1.0.test") == "1.0.test"
    assert keepwarm._installed_hook_cli_version("1.0.test") == "1.0.test"
    assert len(spawned) == 1, "an unchanged launcher and relay build must not respawn"

    os.utime(launcher, ns=(1, 1))  # an update rewrote the launcher
    keepwarm._installed_hook_cli_version("1.0.test")
    keepwarm._installed_hook_cli_version("2.0.test")  # the relay moved build
    assert len(spawned) == 3


def test_a_version_probe_that_times_out_counts_as_skew_and_is_not_cached(
    monkeypatch, tmp_path
) -> None:
    import subprocess

    _installed_launcher(monkeypatch, tmp_path)
    calls: list = []

    def slow(argv, **kwargs):
        calls.append(argv)
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(keepwarm.subprocess, "run", slow)
    monkeypatch.setattr(keepwarm, "_VERSION_CACHE", {})

    assert keepwarm._installed_hook_cli_version("1.0.test") == ""
    assert keepwarm._installed_hook_cli_version("1.0.test") == ""
    assert len(calls) == 2


def test_a_failed_refresh_is_named_and_never_stops_the_relay(capsys) -> None:
    def broken() -> str:
        raise OSError("pipe busy")

    step = keepwarm.ResidentKeepWarm(refresh=broken, clock=lambda: 0.0)
    step()
    assert step.last_outcome == "failed:OSError"
    assert "the next session hook starts the resident itself" in capsys.readouterr().err


@pytest.fixture
def live_resident(monkeypatch):
    """A real resident server answering on the platform transport."""
    from yoke_harness.hook_resident import _ResidentServer

    with resident_test_paths(monkeypatch) as paths:
        lock_fd = os.open(paths.lock, os.O_CREAT | os.O_RDWR, 0o600)
        server = _ResidentServer(str(paths.socket), lock_fd)
        server.load_evaluator()
        stop = threading.Event()

        def serve() -> None:
            while not stop.is_set():
                server.handle_request()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            stop.set()
            server.server_close()
            server.observations.close(drain_timeout=0.1)
            server.http_opener.close()
            os.close(lock_fd)


def test_the_relay_keeps_a_resident_from_retiring_across_its_idle_window(
    monkeypatch, tmp_path, live_resident
) -> None:
    import yoke_cli.hook_resident_client as client

    _registered(monkeypatch, [tmp_path])
    same_build = type(
        "Request", (), {"revision": live_resident.loaded_revision, "environment": {}}
    )()
    monkeypatch.setattr(client, "_request", lambda *_a: same_build)

    def age_to_one_second_before_retiring() -> None:
        live_resident.last_activity = time.monotonic() - (
            RESIDENT_IDLE_TIMEOUT_SECONDS - 1
        )

    # Without the relay, an idle window with no hook retires the resident.
    age_to_one_second_before_retiring()
    time.sleep(1.5)
    assert live_resident.idle_expired()

    # The relay's refresh lands inside that window and keeps it serving.
    age_to_one_second_before_retiring()
    assert keepwarm.keep_resident_warm() == keepwarm.WARM
    time.sleep(1.5)
    assert not live_resident.idle_expired()


class _GonePeer:
    """A queued connection whose caller has already closed its end."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def recv(self, _size):
        raise self.error


@pytest.mark.parametrize(
    "error",
    [BrokenPipeError(109, "The pipe has been ended"), ConnectionResetError(), EOFError()],
)
def test_a_caller_gone_before_its_request_is_quiet(error, capsys) -> None:
    assert receive_request(_GonePeer(error), "rev") is None
    captured = capsys.readouterr()
    assert captured.err == "" and captured.out == ""


def test_serve_command_routes_containment_and_keep_warm_to_each_daemon_cycle(
    monkeypatch, capsys
) -> None:
    ran: list[str] = []

    def contained() -> None:
        ran.append("contain")

    class KeepWarm:
        def __call__(self) -> None:
            ran.append("keep_warm")

    received = []
    monkeypatch.setattr(relay, "is_subagent_execution", lambda: False)
    monkeypatch.setattr(relay, "_contain_stranded_natives", contained)
    monkeypatch.setattr(keepwarm, "ResidentKeepWarm", KeepWarm)
    monkeypatch.setattr(
        relay,
        "serve_release_daemon",
        lambda *, cycle_maintenance: (
            received.append(cycle_maintenance)
            or session_relay_daemon.DaemonOutcome(reason="signal:SIGTERM")
        ),
    )

    assert relay.relay_serve(["--json"]) == 0
    assert len(received) == 1
    received[0]()
    assert ran == ["contain", "keep_warm"]
    assert json.loads(capsys.readouterr().out)["reason"] == "signal:SIGTERM"
