"""Only a new message the next tool hook would deliver counts."""

from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import pytest

import yoke_core.domain.session_message_delivery as message_delivery
from runtime.api.domain.session_message_support_test_support import (
    NOW,
    message_connection,
    selector,
)
from yoke_contracts.api.function_call import (
    ActorContext,
    FunctionCallRequest,
    TargetRef,
)
from yoke_core.domain import watcher_activity
from yoke_core.domain.handlers import session_watcher_activity as handler
from yoke_core.domain.session_message_service import send_message
from yoke_core.domain.watch_message_yield import MessageYield

BEFORE = NOW - timedelta(minutes=1)


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(message_delivery, "utc_now", lambda: NOW)
    connection = message_connection()
    send_message(
        connection,
        actor_id=10,
        sender_session_id="s1",
        selector=selector(session_ids=["s1"]),
        body="Stop and read this.",
        now=NOW,
    )
    return connection


def _count(conn, since=BEFORE):
    return message_delivery.deliverable_message_count(
        conn, session_id="s1", created_after=since
    )


def test_counts_a_message_created_after_the_watch_started(conn) -> None:
    assert _count(conn) == 1
    assert _count(conn, since=NOW) == 0


def test_a_leased_message_counts_again_only_when_its_lease_expires(
    conn, monkeypatch
) -> None:
    assert message_delivery.lease_for_hook(
        conn, session_id="s1", hook_event="PostToolUse", limit=5
    )
    assert _count(conn) == 0
    later = NOW + timedelta(seconds=message_delivery.HOOK_LEASE_SECONDS + 1)
    monkeypatch.setattr(message_delivery, "utc_now", lambda: later)
    assert _count(conn) == 1


@pytest.mark.parametrize("field", ["cancelled_at", "expires_at"])
def test_cancelled_and_expired_messages_never_count(conn, field) -> None:
    conn.execute(
        f"UPDATE session_messages SET {field}=created_at",
    )
    assert _count(conn) == 0


@pytest.mark.parametrize(
    ("surface", "counts"),
    [("claude-cli", True), ("codex-cli", True), ("cursor-cli", False)],
)
def test_only_a_surface_whose_failed_call_hook_injects_counts(
    conn, surface, counts
) -> None:
    """A yielding watch exits non-zero, so its own call ends as a failure."""
    conn.execute("UPDATE harness_sessions SET executor_surface=? WHERE session_id='s1'", (surface,))
    assert _count(conn) == (1 if counts else 0)


def test_a_post_tool_use_only_surface_never_counts(conn, monkeypatch) -> None:
    monkeypatch.setattr(
        message_delivery,
        "capability_for_surface",
        lambda _surface: SimpleNamespace(
            inject_events=("PostToolUse",), failed_tool_event="PostToolUseFailure"
        ),
    )
    assert _count(conn) == 0


def _message_yield() -> MessageYield:
    return MessageYield(args=[], resume_command=" ".join, ready=True)


def _refresh(monkeypatch, tmp_path, message_yield, response) -> dict:
    sent = {}

    def dispatch(**kwargs):
        sent.update(kwargs["payload"])
        return response

    monkeypatch.setattr(watcher_activity.structured_api, "call_dispatcher", dispatch)
    assert watcher_activity.refresh_watcher_activity(
        "s1", progress_capture=tmp_path / "progress", message_yield=message_yield
    )
    return sent


def test_an_older_server_answer_means_no_messages(monkeypatch, tmp_path) -> None:
    message_yield = _message_yield()
    response = SimpleNamespace(success=True, result={"activity_at": "now"})
    sent = _refresh(monkeypatch, tmp_path, message_yield, response)
    assert sent == {"messages_since": message_yield.since}
    running = SimpleNamespace(poll=lambda: None)
    assert not message_yield.reap_if_due(running, ())


def test_the_pulse_handler_returns_the_count_only_when_asked(monkeypatch) -> None:
    from runtime.api.fixtures.pg_testdb import test_database
    from runtime.api.domain.machine_qa_session_seed import seed_qa_session

    with test_database() as db:
        seed_qa_session(db, "pulse-owner", actor_id=1)
        monkeypatch.setattr(handler, "_connect_rw", lambda: nullcontext(db))
        asked = []
        monkeypatch.setattr(
            handler,
            "deliverable_message_count",
            lambda _conn, **kwargs: asked.append(kwargs) or 2,
        )

        def pulse(payload):
            return handler.handle_watcher_activity(
                FunctionCallRequest(
                    function="sessions.watcher_activity",
                    actor=ActorContext(session_id="pulse-owner"),
                    target=TargetRef(kind="global"),
                    payload=payload,
                )
            )

        assert pulse({}).result_payload["deliverable_messages"] == 0
        assert asked == []
        since = "2026-08-22T16:00:00.000000Z"
        counted = pulse({"messages_since": since})
        assert counted.result_payload["deliverable_messages"] == 2
        assert asked == [{"session_id": "pulse-owner", "created_after": NOW}]
        assert pulse({"messages_since": "soon"}).error.code == "payload_invalid"
        db.rollback()


def test_the_count_query_runs_on_the_real_schema() -> None:
    from runtime.api.fixtures.pg_testdb import test_database
    from runtime.api.domain.machine_qa_session_seed import seed_qa_session

    with test_database() as db:
        seed_qa_session(db, "count-owner", actor_id=1)
        db.execute(
            "UPDATE harness_sessions SET executor_surface='claude-cli' "
            "WHERE session_id='count-owner'"
        )
        assert (
            message_delivery.deliverable_message_count(
                db, session_id="count-owner", created_after=BEFORE
            )
            == 0
        )
        db.rollback()
