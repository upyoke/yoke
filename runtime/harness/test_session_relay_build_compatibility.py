"""A source relay refuses work when its server build is older."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_cli.transport import control_plane_payload, source_build_skew
from yoke_contracts.session_control.function_ids import (
    RELAY_LIST_FUNCTION_ID,
    RELAY_REPORT_FUNCTION_ID,
    RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
)
from yoke_contracts.session_control.relay_health import RELAY_NEWER_THAN_SERVER
from yoke_harness import session_relay
from yoke_harness import session_relay_build_compatibility as build_compatibility
from yoke_harness.session_relay_build_compatibility import (
    refresh_relay_build_compatibility,
)
from yoke_harness.session_relay_health import (
    PENDING_REPORT_DIR_NAME,
    observe_relay_health,
    record_relay_run_refusal,
)
from yoke_harness.session_relay_inventory import RelayInventory
from yoke_harness.session_relay_daemon import serve_forever
from yoke_harness.session_relay_outcomes import ServeOnceOutcome
from yoke_harness.session_relay_report_delivery import deliver_terminal_report


MACHINE_ID = "11111111-1111-4111-8111-111111111111"
LOCAL_REVISION = "a" * 40
SERVER_REVISION = "v0.1.1+launch.365"
PINNED_RELEASE = "0.1.1+launch.368"


@pytest.fixture(autouse=True)
def _clear_observed_server_build(monkeypatch):
    monkeypatch.setattr(
        build_compatibility,
        "local_handshake_version",
        lambda: PINNED_RELEASE,
    )
    control_plane_payload.observe_server_build("")
    yield
    control_plane_payload.observe_server_build("")


def _ahead() -> source_build_skew.BuildComparison:
    return source_build_skew.BuildComparison(
        source_build_skew.AHEAD,
        local_head=LOCAL_REVISION,
        server_build=SERVER_REVISION,
        ahead_by=30,
    )


def _inventory() -> RelayInventory:
    return RelayInventory(
        relay_id=f"machine:{MACHINE_ID}",
        machine_id=MACHINE_ID,
        hostname="relay-host",
        relay_version="source",
        project_ids=(10,),
        surface_versions={"codex-cli": "1.2.3"},
    )


def test_stable_read_uses_handshake_to_persist_named_refusal(tmp_path: Path) -> None:
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs)
        control_plane_payload.observe_server_build(SERVER_REVISION, _ahead())
        return SimpleNamespace(success=True)

    refusal = refresh_relay_build_compatibility(
        dispatch,
        state_dir=tmp_path,
        timeout_s=10,
    )

    assert refusal is not None
    assert calls[0]["function_id"] == RELAY_LIST_FUNCTION_ID
    assert calls[0]["payload"] == {"limit": 1}
    health = observe_relay_health(tmp_path)
    assert health["state"] == "refused"
    assert health["run_refusal"] == {
        "reason": RELAY_NEWER_THAN_SERVER,
        "pinned_release": PINNED_RELEASE,
        "local_revision": LOCAL_REVISION,
        "server_revision": SERVER_REVISION,
        "ahead_by": 30,
        "observed_at": health["run_refusal"]["observed_at"],
        "recovery": "deploy",
    }


def test_compatible_current_observation_clears_refusal_and_claims(
    tmp_path: Path, monkeypatch
) -> None:
    record_relay_run_refusal(
        tmp_path,
        pinned_release=PINNED_RELEASE,
        local_revision=LOCAL_REVISION,
        server_revision=SERVER_REVISION,
        ahead_by=30,
    )
    current_server = "v0.1.1+launch.368"
    control_plane_payload.observe_server_build(
        current_server,
        source_build_skew.BuildComparison(
            source_build_skew.EQUAL,
            local_head=LOCAL_REVISION,
            server_build=current_server,
        ),
    )
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs["function_id"])
        if kwargs["function_id"] == RELAY_LIST_FUNCTION_ID:
            return SimpleNamespace(success=True)
        return SimpleNamespace(
            success=True,
            result={"state": "active", "next_poll_seconds": 60, "jobs": []},
        )

    monkeypatch.setattr(session_relay, "call_dispatcher", dispatch)

    outcome = session_relay.serve_once(
        state_dir=tmp_path,
        inventory_provider=_inventory,
        runner=lambda _job: pytest.fail("a compatible relay should not run jobs"),
        clock=lambda: 1000.0,
    )

    assert outcome.state == "active"
    # The poll asks for due review reads before it claims jobs.
    assert calls == [
        RELAY_LIST_FUNCTION_ID,
        RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
        session_relay.RELAY_CLAIM_FUNCTION_ID,
    ]
    assert observe_relay_health(tmp_path)["state"] == "healthy"


def test_new_release_discards_old_release_refusal_before_a_failed_probe(
    tmp_path: Path,
) -> None:
    record_relay_run_refusal(
        tmp_path,
        pinned_release="0.1.1+launch.367",
        local_revision=LOCAL_REVISION,
        server_revision=SERVER_REVISION,
        ahead_by=30,
    )

    refusal = refresh_relay_build_compatibility(
        lambda **_kwargs: (_ for _ in ()).throw(OSError("offline")),
        state_dir=tmp_path,
        timeout_s=10,
    )

    assert refusal is None
    assert observe_relay_health(tmp_path)["state"] == "healthy"


def test_refused_cycle_stops_after_compatible_probe_without_running_a_job(
    tmp_path: Path, monkeypatch
) -> None:
    report_payload = {
        "relay_id": f"machine:{MACHINE_ID}",
        "machine_id": MACHINE_ID,
        "job_kind": "launch",
        "job_id": "22222222-2222-4222-8222-222222222222",
        "lease_id": "33333333-3333-4333-8333-333333333333",
        "result": "outcome_unknown",
    }

    def offline(**_kwargs):
        raise OSError("offline")

    deliver_terminal_report(
        offline,
        RELAY_REPORT_FUNCTION_ID,
        report_payload,
        state_dir=tmp_path,
        timeout_s=10,
    )
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs)
        if kwargs["function_id"] == RELAY_LIST_FUNCTION_ID:
            control_plane_payload.observe_server_build(SERVER_REVISION, _ahead())
            return SimpleNamespace(success=True, result={"relays": [], "count": 0})
        return SimpleNamespace(
            success=False,
            error=SimpleNamespace(code="payload_invalid"),
        )

    monkeypatch.setattr(session_relay, "call_dispatcher", dispatch)

    outcome = session_relay.serve_once(
        state_dir=tmp_path,
        inventory_provider=_inventory,
        runner=lambda _job: pytest.fail("a refused relay must not run jobs"),
        clock=lambda: 1000.0,
    )

    assert outcome.state == RELAY_NEWER_THAN_SERVER
    assert outcome.local_revision == LOCAL_REVISION
    assert outcome.server_revision == SERVER_REVISION
    assert outcome.recovery == "deploy"
    assert [call["function_id"] for call in calls] == [RELAY_LIST_FUNCTION_ID]
    assert list((tmp_path / PENDING_REPORT_DIR_NAME).glob("*.json"))


def test_equal_server_observation_clears_the_refusal(tmp_path: Path) -> None:
    def ahead_probe(**_kwargs):
        control_plane_payload.observe_server_build(SERVER_REVISION, _ahead())
        return SimpleNamespace(success=True)

    refresh_relay_build_compatibility(
        ahead_probe,
        state_dir=tmp_path,
        timeout_s=10,
    )

    def equal_probe(**_kwargs):
        control_plane_payload.observe_server_build(
            "v0.1.1+launch.366",
            source_build_skew.BuildComparison(
                source_build_skew.EQUAL,
                local_head=LOCAL_REVISION,
                server_build="v0.1.1+launch.366",
            ),
        )
        return SimpleNamespace(success=True)

    refresh_relay_build_compatibility(
        equal_probe,
        state_dir=tmp_path,
        timeout_s=10,
    )

    assert observe_relay_health(tmp_path)["state"] == "healthy"


def test_unknown_comparison_does_not_erase_a_grounded_refusal(tmp_path: Path) -> None:
    def ahead_probe(**_kwargs):
        control_plane_payload.observe_server_build(SERVER_REVISION, _ahead())
        return SimpleNamespace(success=True)

    refresh_relay_build_compatibility(
        ahead_probe,
        state_dir=tmp_path,
        timeout_s=10,
    )

    def unknown_probe(**_kwargs):
        control_plane_payload.observe_server_build(
            "v0.1.1+launch.366",
            source_build_skew.BuildComparison(
                source_build_skew.UNKNOWN,
                server_build="v0.1.1+launch.366",
                reason="server build commit is not present",
            ),
        )
        return SimpleNamespace(success=True)

    refresh_relay_build_compatibility(
        unknown_probe,
        state_dir=tmp_path,
        timeout_s=10,
    )

    assert observe_relay_health(tmp_path)["state"] == "refused"


def test_build_refusal_logs_named_reason_and_both_revisions(
    tmp_path: Path, caplog
) -> None:
    caplog.set_level(logging.WARNING, logger="yoke_harness.session_relay_failure_log")

    serve_forever(
        state_dir=tmp_path,
        cycle=lambda **_kwargs: ServeOnceOutcome(
            RELAY_NEWER_THAN_SERVER,
            60,
            error_code=RELAY_NEWER_THAN_SERVER,
            error_detail=(
                f"{RELAY_NEWER_THAN_SERVER}: relay revision aaaaaaaaaaaa is 30 "
                "commit(s) ahead of server revision v0.1.1+launch.365; "
                "recovery: deploy"
            ),
        ),
        stop_after_cycles=1,
        idle_tick_seconds=0,
        install_signals=False,
    )

    assert RELAY_NEWER_THAN_SERVER in caplog.text
    assert "aaaaaaaaaaaa" in caplog.text
    assert "v0.1.1+launch.365" in caplog.text
    assert "recovery: deploy" in caplog.text
