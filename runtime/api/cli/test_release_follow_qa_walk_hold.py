"""A governed QA walk's scratch holds the relay's CLI follow until handback."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from queue import Queue
from threading import current_thread
from types import SimpleNamespace

import pytest

from yoke_cli.commands.adapters import session_control_relay_release
from yoke_cli.config import operator_cli_release_follow, self_update
from yoke_contracts import qa_mission_scratch
from yoke_contracts.machine_config import relay_instance
from yoke_core.tools import session_relay_release
from yoke_harness import session_relay_daemon
from yoke_harness.posix_mission_operations import posix_mission_scratch_path

CANDIDATE = "0.2.0.202611290010"
SERVED = "0.2.0.202611290053"
EXECUTION_ID = "92cfee2f-walk"


@pytest.fixture
def machine(monkeypatch, tmp_path):
    """A test machine whose installed CLI is the walk's candidate build."""
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "home"))
    scratch_root = tmp_path / "scratch"
    monkeypatch.setattr(
        operator_cli_release_follow, "local_mission_scratch_root", lambda: scratch_root
    )
    launcher = tmp_path / "yoke"
    launcher.touch()
    state = SimpleNamespace(version=CANDIDATE, actions=[])

    def probe(argv, **_kwargs):
        state.actions.append("probe")
        return subprocess.CompletedProcess(argv, 0, stdout=state.version)

    def install(target, _launcher, *, env):
        state.actions.append("install")
        state.version = target

    def refresh(*_args):
        state.actions.append("refresh")
        return []

    monkeypatch.setattr(self_update, "resolve_target", lambda *, version: version)
    monkeypatch.setattr(self_update, "install_release", install)
    monkeypatch.setattr(operator_cli_release_follow, "_refresh_checkouts", refresh)
    return SimpleNamespace(
        state=state,
        probe=probe,
        launcher=launcher,
        state_dir=tmp_path,
        scratch=scratch_root / EXECUTION_ID,
        record_path=tmp_path / operator_cli_release_follow.FOLLOW_RECORD_NAME,
    )


def _follow(machine):
    return operator_cli_release_follow.follow_release(
        SERVED, machine.state_dir, run=machine.probe, executable=machine.launcher
    )


def test_relay_keeps_the_candidate_through_the_walk_and_follows_after_handback(
    machine, monkeypatch, tmp_path
) -> None:
    instance = SimpleNamespace(
        environment="prod", state_dir=tmp_path, follows_served_release=True,
        machine_active=True,
    )
    monkeypatch.setattr(relay_instance, "resolve_relay_instance", lambda: instance)
    monkeypatch.setattr(
        session_relay_release, "relay_release_status",
        lambda **_kwargs: SimpleNamespace(
            current=True, pinned_release=SERVED,
            runtime_python=Path(sys.prefix) / "bin" / "python",
        ),
    )
    follow = operator_cli_release_follow.follow_release
    attempts = Queue()

    def run_follow(release, state_dir):
        attempts.put(current_thread())
        return follow(release, state_dir, run=machine.probe, executable=machine.launcher)

    monkeypatch.setattr(operator_cli_release_follow, "follow_release", run_follow)

    def wait_for_follow():
        thread = attempts.get(timeout=5)
        thread.join(timeout=5)
        assert not thread.is_alive()

    def serve_forever(*, cycle_maintenance, **_kwargs):
        for _ in range(2):
            cycle_maintenance()
            wait_for_follow()
            record = json.loads(machine.record_path.read_text())
            assert record["outcome"] == "deferred_qa_walk_active"
            assert record["qa_walks"] == [EXECUTION_ID]
            assert SERVED in record["recovery"]
            assert machine.state.actions == []
            assert machine.state.version == CANDIDATE
        machine.scratch.rmdir()  # walk-end hands the machine back
        cycle_maintenance()
        wait_for_follow()
        record = json.loads(machine.record_path.read_text())
        assert record["outcome"] == "updated"
        assert (record["before"], record["after"]) == (CANDIDATE, SERVED)
        cycle_maintenance()

    monkeypatch.setattr(session_relay_daemon, "serve_forever", serve_forever)
    machine.scratch.mkdir(parents=True)  # walk-start
    session_control_relay_release.serve_release_daemon()
    assert machine.state.actions == ["probe", "install", "probe", "refresh"]


def test_a_follow_already_in_progress_stops_before_activation(machine) -> None:
    def probe_then_walk_starts(argv, **kwargs):
        completed = machine.probe(argv, **kwargs)
        machine.scratch.mkdir(parents=True)
        return completed

    record = operator_cli_release_follow.follow_release(
        SERVED, machine.state_dir, run=probe_then_walk_starts,
        executable=machine.launcher,
    )

    assert record["outcome"] == "deferred_qa_walk_active"
    assert record["before"] == CANDIDATE
    assert machine.state.actions == ["probe"]
    assert machine.state.version == CANDIDATE


def test_aborted_walk_scratch_holds_until_reset_clears_it(machine) -> None:
    machine.scratch.mkdir(parents=True)
    other = machine.scratch.parent / "earlier-aborted-walk"
    other.mkdir()

    held = _follow(machine)
    assert held["outcome"] == "deferred_qa_walk_active"
    assert held["qa_walks"] == [EXECUTION_ID, "earlier-aborted-walk"]

    machine.scratch.rmdir()
    assert _follow(machine)["qa_walks"] == ["earlier-aborted-walk"]
    other.rmdir()  # the reset's stale-scratch sweep
    assert _follow(machine)["outcome"] == "updated"
    assert machine.state.version == SERVED


def test_ordinary_machine_follows_unattended(machine) -> None:
    machine.scratch.parent.mkdir()
    (machine.scratch.parent / ".DS_Store").write_text("")

    record = _follow(machine)

    assert record["outcome"] == "updated"
    assert "qa_walks" not in record
    assert machine.state.actions == ["probe", "install", "probe", "refresh"]


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="needs an unreadable directory"
)
def test_an_unlistable_scratch_root_holds_and_names_it(machine) -> None:
    machine.scratch.parent.mkdir()
    machine.scratch.parent.chmod(0)
    try:
        record = _follow(machine)
    finally:
        machine.scratch.parent.chmod(0o700)

    assert record["outcome"] == "deferred_qa_walk_active"
    assert str(machine.scratch.parent) in record["qa_walk_error"]
    assert machine.state.actions == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX host scratch layout")
def test_the_guard_reads_where_walk_start_writes() -> None:
    walk_scratch = Path(posix_mission_scratch_path(EXECUTION_ID))
    assert walk_scratch.parent == qa_mission_scratch.local_mission_scratch_root()
