"""A relay leaves a sibling relay's session records for their owner to report."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from yoke_contracts.machine_config.relay_instance import RelayInstanceError
from yoke_harness import (
    session_launch_containment,
    session_launch_handles,
    session_relay_health,
    session_relay_launch_settlement,
    session_relay_native_diagnostics,
    session_relay_record_ownership,
    session_relay_report_delivery,
)
from yoke_harness.session_launch_containment import (
    record_supervised_native,
    release_supervised_native,
    supervision_record_path,
)
from yoke_harness.session_relay_launch_settlement import (
    report_unregistered_launch_deaths,
)
from yoke_harness.session_relay_native_capture_format import compose_capture
from yoke_harness.session_relay_native_diagnostics import (
    diagnostic_reference,
    native_diagnostic_path,
)
from yoke_harness.session_relay_native_turn_custody import running_native_for_session
from yoke_harness.session_relay_process_liveness import report_verified_dead_sessions
from yoke_harness.session_relay_resume_settlement import settle_finished_native_resumes


pytestmark = pytest.mark.windows

ATTEMPT = "11111111-1111-4111-8111-111111111111"
LEGACY = "99999999-9999-4999-8999-999999999999"
SESSION = "22222222-2222-4222-8222-222222222222"
INVENTORY = SimpleNamespace(relay_id="machine:m", machine_id="m", project_ids=(1,))


class _Server:
    """One connection's server, answering every report the same way."""

    def __init__(self, *, result=None, error: str = "") -> None:
        self.calls: list[dict] = []
        self._response = SimpleNamespace(
            success=not error,
            result=result or {},
            error=SimpleNamespace(code=error, message=""),
        )

    def __call__(self, *, payload, **_kwargs):
        self.calls.append(payload)
        return self._response


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """Two relays of one throwaway machine, sharing custody, handles and anchors."""
    instances = tmp_path / "relay-instances"
    folders = SimpleNamespace(
        owner=instances / "0123456789abcdef",
        foreign=instances / "fedcba9876543210",
        custody=tmp_path / "custody",
        handles=tmp_path / "handles",
        anchors=tmp_path / "anchors",
    )
    folders.handles.mkdir()
    folders.anchors.mkdir()
    native_diagnostic_path(
        diagnostic_reference(SESSION), state_dir=folders.foreign, create=True
    )
    for module in (session_launch_handles, session_relay_launch_settlement):
        monkeypatch.setattr(module, "native_handle_directory", lambda: folders.handles)
    return folders


def _record(machine, kind: str, *, lease: str | None = "lease", alive: bool = False):
    """Record one native the owner started, and end it unless ``alive``."""
    capture = native_diagnostic_path(
        diagnostic_reference(ATTEMPT), state_dir=machine.owner, create=True
    )
    if not alive:
        capture.write_bytes(
            compose_capture(
                stdout=b"", stderr=b"", exit_code=0, exit_at="2026-11-30T14:25:20Z"
            )
        )
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True
    )
    recorded = False
    try:
        recorded = record_supervised_native(
            ATTEMPT,
            process.pid,
            native_session_id=SESSION,
            supervision_kind=kind,
            capture_path=capture,
            lease_id=lease,
            state_dir=machine.custody,
        )
        assert recorded
    finally:
        if not alive or not recorded:
            process.kill()
            process.wait()
    return supervision_record_path(ATTEMPT, machine.custody), process


def _settle(machine, relay: Path, server: _Server):
    return settle_finished_native_resumes(
        server,
        "session_control.relay.report",
        relay_id="machine:m",
        machine_id="m",
        state_dir=relay,
        custody_state_dir=machine.custody,
        timeout_s=5,
    )


def _liveness(machine, relay: Path, server: _Server):
    return report_verified_dead_sessions(
        server,
        INVENTORY,
        state_dir=machine.custody,
        diagnostic_state_dir=relay,
        anchors_dir=machine.anchors,
    )


def _launches(machine, relay: Path, server: _Server):
    return report_unregistered_launch_deaths(
        server, INVENTORY, state_dir=relay, custody_state_dir=machine.custody
    )


def _not_found() -> _Server:
    return _Server(
        result={"skipped": [{"session_id": SESSION, "status": "session_not_found"}]}
    )


def test_settlement_leaves_a_sibling_resume_for_its_owner(machine) -> None:
    record, _process = _record(machine, "resume")
    foreign = _Server(error="attempt_missing")

    assert _settle(machine, machine.foreign, foreign) == ()
    assert foreign.calls == []
    assert record.exists()
    assert not (machine.foreign / "quarantined-reports").exists()

    owner = _Server()
    assert _settle(machine, machine.owner, owner) == (ATTEMPT,)
    assert [call["job_id"] for call in owner.calls] == [ATTEMPT]
    assert not record.exists()


def test_settlement_keeps_a_rejection_permanent_for_its_own_resume(machine) -> None:
    record, _process = _record(machine, "resume")
    owner = _Server(error="attempt_missing")

    assert _settle(machine, machine.owner, owner) == (ATTEMPT,)
    assert len(owner.calls) == 1
    assert not record.exists()


def _as_resume(machine, record: Path) -> list[Path]:
    return [record]


def _as_handle(machine, record: Path) -> list[Path]:
    payload = json.loads(record.read_text(encoding="utf-8"))
    handle = machine.handles / f"{ATTEMPT}.json"
    handle.write_text(
        json.dumps({**payload, "target_session_id": SESSION}), encoding="utf-8"
    )
    record.unlink()
    return [handle]


def _as_resume_and_anchor(machine, record: Path) -> list[Path]:
    payload = json.loads(record.read_text(encoding="utf-8"))
    anchor = machine.anchors / f"{payload['pid']}.json"
    anchor.write_text(
        json.dumps(
            {
                "session_id": SESSION,
                "anchor_pid": payload["pid"],
                "anchor_start_time": payload["process_start_time"],
            }
        ),
        encoding="utf-8",
    )
    return [record, anchor]


@pytest.mark.parametrize("shape", [_as_resume, _as_handle, _as_resume_and_anchor])
# A Codex resume carries no lease, so liveness is the path that reports it.
@pytest.mark.parametrize("lease", ["lease", None])
def test_liveness_leaves_a_sibling_session_for_its_owner(machine, shape, lease) -> None:
    record, _process = _record(machine, "resume", lease=lease)
    records = shape(machine, record)
    foreign = _not_found()

    assert _liveness(machine, machine.foreign, foreign) == ()
    assert foreign.calls == []
    assert all(path.exists() for path in records)

    owner = _Server(result={"ended": [SESSION]})
    assert _liveness(machine, machine.owner, owner) == (SESSION,)
    assert [s["session_id"] for s in owner.calls[0]["sessions"]] == [SESSION]
    assert not any(path.exists() for path in records)


def test_liveness_matches_a_sibling_record_by_either_session_id(machine) -> None:
    record, _process = _record(machine, "resume")
    _custody, anchor = _as_resume_and_anchor(machine, record)
    payload = json.loads(record.read_text(encoding="utf-8"))
    payload["target_session_id"] = "33333333-3333-4333-8333-333333333333"
    record.write_text(json.dumps(payload), encoding="utf-8")
    foreign = _not_found()

    assert _liveness(machine, machine.foreign, foreign) == ()
    assert foreign.calls == []
    assert record.exists() and anchor.exists()


def test_liveness_still_prunes_its_own_and_legacy_records(machine) -> None:
    record, _process = _record(machine, "resume")
    owner = _not_found()
    assert _liveness(machine, machine.owner, owner) == ()
    assert len(owner.calls) == 1
    assert not record.exists()

    record, _process = _record(machine, "resume")
    payload = json.loads(record.read_text(encoding="utf-8"))
    payload.pop("capture_path")
    record.write_text(json.dumps(payload), encoding="utf-8")
    foreign = _not_found()
    assert _liveness(machine, machine.foreign, foreign) == ()
    assert len(foreign.calls) == 1
    assert not record.exists()


def test_launch_report_leaves_a_sibling_launch_for_its_owner(machine) -> None:
    record, _process = _record(machine, "launch")
    status = {"launch_id": ATTEMPT, "status": "launch_not_found"}
    foreign = _Server(result={"skipped_launches": [status]})

    assert _launches(machine, machine.foreign, foreign) == ()
    assert foreign.calls == []
    assert record.exists()

    owner = _Server(result={"closed_launches": [ATTEMPT]})
    assert _launches(machine, machine.owner, owner) == (ATTEMPT,)
    assert [e["launch_id"] for e in owner.calls[0]["launches"]] == [ATTEMPT]
    assert not record.exists()


def test_a_sibling_native_still_holds_the_session_machine_wide(machine) -> None:
    record, process = _record(machine, "resume", alive=True)
    try:
        running = running_native_for_session(SESSION, custody_state_dir=machine.custody)
        assert running is not None and running.pid == process.pid
        release_supervised_native(ATTEMPT, state_dir=machine.custody)
        assert record.exists()
    finally:
        process.kill()
        process.wait()


def _own_folder_lookup_fails(machine, monkeypatch):
    def unresolved() -> Path:
        raise RelayInstanceError("injected: no connection selected")

    monkeypatch.setattr(session_relay_record_ownership, "relay_state_dir", unresolved)
    # Only the ownership check loses the folder; reporting still has one.
    for module in (
        session_relay_health,
        session_relay_native_diagnostics,
        session_relay_report_delivery,
    ):
        monkeypatch.setattr(module, "relay_state_dir", lambda: machine.foreign)
    return None


def _path_fails(target: Path, machine, monkeypatch):
    resolve = Path.resolve

    def denied(self, strict=False):
        if self == target:
            raise PermissionError("injected: folder unreadable")
        return resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", denied)
    return machine.foreign


def _own_folder_path_fails(machine, monkeypatch):
    return _path_fails(machine.foreign, machine, monkeypatch)


def _capture_path_fails(machine, monkeypatch):
    return _path_fails(machine.owner / "native-diagnostics", machine, monkeypatch)


# A legacy record beside the unchecked one shows that the pass continues.
@pytest.mark.parametrize(
    "fail", [_own_folder_lookup_fails, _own_folder_path_fails, _capture_path_fails]
)
@pytest.mark.parametrize("path", ["settlement", "launches", "liveness"])
def test_an_unchecked_owner_keeps_the_record_and_continues(
    machine, monkeypatch, fail, path
) -> None:
    record, _process = _record(machine, "launch" if path == "launches" else "resume")
    payload = json.loads(record.read_text(encoding="utf-8"))
    other_session = "44444444-4444-4444-8444-444444444444"
    legacy = supervision_record_path(LEGACY, machine.custody)
    payload |= {"launch_id": LEGACY, "capture_path": None}
    payload["native_session_id"] = other_session
    legacy.write_text(json.dumps(payload), encoding="utf-8")
    custody = record.parent
    monkeypatch.setattr(
        session_launch_containment, "_directory", lambda _state=None: custody
    )
    machine.custody = None  # Liveness falls back to this before this relay's folder.
    relay = fail(machine, monkeypatch)
    if path == "settlement":
        server = _Server()
        assert _settle(machine, relay, server) == (LEGACY,)
        assert [call["job_id"] for call in server.calls] == [LEGACY]
    elif path == "launches":
        server = _Server(result={"closed_launches": [LEGACY]})
        assert _launches(machine, relay, server) == (LEGACY,)
    else:
        server = _Server(result={"ended": [other_session]})
        assert _liveness(machine, relay, server) == (other_session,)
        assert [s["session_id"] for s in server.calls[0]["sessions"]] == [other_session]
    assert len(server.calls) == 1
    assert record.exists() and not legacy.exists()
