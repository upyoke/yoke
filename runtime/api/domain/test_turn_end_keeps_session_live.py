# ruff: noqa: F811
"""Stop ends a turn; SessionEnd or a verified process exit ends the session."""

from __future__ import annotations

import json

import pytest

from runtime.api.domain.session_process_liveness_report_test_support import (
    EVIDENCE,
    _apply,
    _ghost,
    _session_row,
    conn as conn,
)
from runtime.api.sessions_api_stale_test_helpers import _ago_minutes
from yoke_core.hooks import session_dispatch
from yoke_core.hooks.identity import AMBIENT_ENV_VARS
from yoke_core.hooks.remote_lifecycle import run_remote_session_lifecycle
from yoke_core.hooks.types import HookContext
from yoke_harness import session_launch_handles
from yoke_harness.session_relay_process_liveness import verified_dead_sessions

PID = 4003
START = "1699999998"
FAMILIES = ("claude", "codex", "cursor")


def _local_hook(event_name, context):
    return session_dispatch.evaluate(context)


def _relayed_hook(event_name, context):
    run_remote_session_lifecycle(event_name, context)


@pytest.fixture(params=[_local_hook, _relayed_hook], ids=["local", "relayed"])
def fire(request, monkeypatch, tmp_path):
    # A session running these tests must not outrank the payload's session.
    for name in AMBIENT_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        session_dispatch, "_root_and_db", lambda _record: (str(tmp_path), "db")
    )
    monkeypatch.setattr(session_dispatch, "_is_yoke_target", lambda *_args: True)

    def run(event_name, session_id, family):
        return request.param(
            event_name,
            HookContext(
                event_name=event_name,
                executor_family=family,
                executor_surface=family,
                payload={"session_id": session_id},
                session_id=session_id,
            ),
        )

    return run


def _set_activity(conn, session_id, stamp):
    conn.execute(
        "UPDATE harness_sessions SET last_heartbeat=%s, last_tool_call_at=%s "
        "WHERE session_id=%s",
        (stamp, stamp, session_id),
    )
    conn.commit()


@pytest.mark.parametrize("family", FAMILIES)
def test_stop_keeps_a_live_process_session_until_the_process_exits(
    conn, fire, monkeypatch, tmp_path, family
):
    session_id = _ghost(conn)
    _set_activity(conn, session_id, _ago_minutes(0))
    anchors = tmp_path / "anchors"
    anchors.mkdir()
    (anchors / f"{PID}.json").write_text(
        json.dumps(
            {
                "session_id": session_id,
                "anchor_pid": PID,
                "anchor_start_time": START,
            }
        )
    )
    monkeypatch.setattr(
        session_launch_handles, "native_handle_directory", lambda: tmp_path / "none"
    )

    def dead(start_time):
        return verified_dead_sessions(
            state_dir=tmp_path / "state",
            anchors_dir=anchors,
            start_time_of=lambda _pid: start_time,
        )

    fire("Stop", session_id, family)
    conn.commit()

    assert _session_row(conn, session_id)["ended_at"] is None
    assert dead(START) == ()

    (exited,) = dead(None)
    assert exited.session_id == session_id
    # An anchor-only report keeps its stale-TTL precondition.
    assert _apply(conn, session_id, evidence=exited.evidence)["skipped"] == [
        {"session_id": session_id, "status": "liveness_active"}
    ]
    _set_activity(conn, session_id, _ago_minutes(120))
    assert _apply(conn, session_id, evidence=exited.evidence)["ended"] == [session_id]
    assert _session_row(conn, session_id)["ended_at"] is not None


def test_a_launched_worker_ends_as_soon_as_its_exit_is_reported(conn, fire):
    session_id = _ghost(conn)
    _set_activity(conn, session_id, _ago_minutes(0))

    fire("Stop", session_id, "codex")
    conn.commit()

    assert _session_row(conn, session_id)["ended_at"] is None
    assert _apply(conn, session_id, evidence=EVIDENCE)["ended"] == [session_id]


@pytest.mark.parametrize("family", FAMILIES)
def test_session_end_still_ends_an_empty_session(conn, fire, family):
    session_id = _ghost(conn)

    fire("SessionEnd", session_id, family)
    conn.commit()

    assert _session_row(conn, session_id)["ended_at"] is not None
