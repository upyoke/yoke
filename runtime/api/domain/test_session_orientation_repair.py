"""A session that misses its orientation block gets it on the next event.

Orientation is composed in one short-lived hook process and printed for the
harness to read, and the block can still be lost between those two moments:
a deny prints its own message in place of the merged allow stdout, and a
hook the harness kills on its own timeout prints nothing at all. A live
Cursor session hit exactly that during a relay-turbulence window and then
ran its whole life un-oriented, because the composer had already recorded
the session as oriented.

These regressions pin the repair: delivery — not composition — is what
retires a session's orientation, a block whose request ended undelivered
(settled lost, as the hook adapter does) returns on the next context-bearing
event for that harness, the repeat says so where both the
operator and the agent can see it, and a session that was oriented cleanly
never gets a second copy.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runtime.hook_deadline_test_support import orient
from yoke_contracts.hook_runner.chain_registry import (
    session_orientation_event,
    session_orientation_redelivery_events,
)
from yoke_core.domain import session_orientation as so
from yoke_core.domain import session_orientation_delivery as delivery
from yoke_core.domain.project_scratch_roots import ENV_KEY as SCRATCH_ROOT_ENV_KEY

pytestmark = pytest.mark.usefixtures("bound_project_context")


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    """A minimal managed project: the .yoke dir the installer always makes."""
    (tmp_path / ".yoke").mkdir()
    return tmp_path


@pytest.fixture(autouse=True)
def isolated_markers(tmp_path_factory, monkeypatch) -> None:
    """Point the attempt/delivery markers at a per-test scratch root."""
    monkeypatch.setenv(
        SCRATCH_ROOT_ENV_KEY,
        str(tmp_path_factory.mktemp("markers")),
    )
    delivery._request_claim.set(None)
    monkeypatch.setenv("CURSOR_INVOKED_AS", "cursor-agent")
    monkeypatch.setattr(
        "yoke_harness.hooks.identity.detect_executor", lambda: "claude-code"
    )


def _payload(root: Path, session_id: str = "sess-abc") -> str:
    return json.dumps(
        {
            "session_id": session_id,
            "cwd": str(root),
            "hook_event_name": "UserPromptSubmit",
        }
    )


def _cursor_payload(
    root: Path,
    session_id: str = "sess-cursor",
    event: str = "sessionStart",
) -> str:
    return json.dumps(
        {
            "hook_event_name": event,
            "session_id": session_id,
            "conversation_id": session_id,
            "workspace_roots": [str(root)],
        }
    )


def test_a_lost_block_comes_back_on_the_next_prompt(project: Path) -> None:
    # The composing process never confirmed delivery, so as far as the
    # session is concerned the block never arrived — and the next prompt is
    # the first chance to say so.
    lost = orient("UserPromptSubmit", _payload(project))
    delivery.settle_orientation_attempt()
    repeat = orient("UserPromptSubmit", _payload(project))

    assert lost is not None
    assert repeat is not None
    assert so.ORIENTATION_HEADING in repeat
    assert "Your Session: sess-abc" in repeat


def test_the_repeat_lands_exactly_once(project: Path) -> None:
    orient("UserPromptSubmit", _payload(project))
    delivery.settle_orientation_attempt()
    repeat = orient("UserPromptSubmit", _payload(project))
    so.confirm_orientation_delivery(repeat)
    third = orient("UserPromptSubmit", _payload(project))

    assert repeat is not None
    assert third is None


def test_a_delivered_block_is_never_sent_twice(project: Path) -> None:
    first = orient("UserPromptSubmit", _payload(project))
    so.confirm_orientation_delivery(first)
    second = orient("UserPromptSubmit", _payload(project))

    assert first is not None
    assert "NOTE:" not in first
    assert second is None


def test_the_miss_is_visible_to_the_operator_and_the_agent(
    project: Path,
    capsys,
) -> None:
    # A session that started without its bearings is otherwise invisible:
    # the block simply never appeared and nothing later says so.
    orient("UserPromptSubmit", _payload(project))
    delivery.settle_orientation_attempt()
    capsys.readouterr()
    repeat = orient("UserPromptSubmit", _payload(project))

    assert repeat is not None
    assert repeat.startswith("NOTE: this session's startup orientation")
    err = capsys.readouterr().err
    assert so.ORIENTATION_REDELIVERED_MARKER in err
    assert "sess-abc" in err


def test_confirming_delivery_needs_the_composing_process(project: Path) -> None:
    # Confirmation carries no session argument on purpose: it is the
    # composing process reporting on itself, and a process that composed
    # nothing must not retire someone else's pending orientation.
    so.confirm_orientation_delivery("")

    assert not delivery.orientation_delivered("sess-abc")
    assert orient("UserPromptSubmit", _payload(project)) is not None


def test_cursor_repairs_on_its_tool_result_event(project: Path) -> None:
    # Cursor's prompt hook answers block/allow only, so the tool-result
    # event is the session's one repeating injection channel.
    lost = orient(
        "SessionStart",
        _cursor_payload(project),
        cursor=True,
    )
    delivery.settle_orientation_attempt()
    repeat = orient(
        "PostToolUse",
        _cursor_payload(project, event="postToolUse"),
        cursor=True,
    )

    assert lost is not None
    assert repeat is not None
    assert "Your Session: sess-cursor" in repeat


def test_cursor_stays_silent_once_its_startup_block_landed(project: Path) -> None:
    orient("SessionStart", _cursor_payload(project), cursor=True)
    so.confirm_orientation_delivery("orientation body")
    repeat = orient(
        "PostToolUse",
        _cursor_payload(project, event="postToolUse"),
        cursor=True,
    )

    assert repeat is None


def test_cursor_first_prompt_orients_a_chat_that_had_no_session_start(project: Path) -> None:
    # Cursor desktop fires no sessionStart for the first chat in a new window;
    # its beforeSubmitPrompt reply carries additional_context, so it orients.
    block = orient(
        "UserPromptSubmit",
        _cursor_payload(project, event="beforeSubmitPrompt"),
        cursor=True,
    )
    so.confirm_orientation_delivery(block)
    repeat = orient(
        "UserPromptSubmit",
        _cursor_payload(project, event="beforeSubmitPrompt"),
        cursor=True,
    )

    assert block is not None and "Your Session: sess-cursor" in block
    assert repeat is None


def test_cursor_prompt_stays_silent_once_session_start_landed(project: Path) -> None:
    orient("SessionStart", _cursor_payload(project), cursor=True)
    so.confirm_orientation_delivery("orientation body")

    assert (
        orient(
            "UserPromptSubmit",
            _cursor_payload(project, event="beforeSubmitPrompt"),
            cursor=True,
        )
        is None
    )


@pytest.mark.parametrize("cursor", [False, True])
def test_every_harness_has_a_repeating_repair_channel(cursor: bool) -> None:
    # A repair event that fires once per session cannot repair anything:
    # Claude and Codex reuse their per-prompt channel; Cursor adds the
    # tool-result event, which also fires in print mode with no prompt hook.
    startup = session_orientation_event(cursor=cursor)
    repair = session_orientation_redelivery_events(cursor=cursor)

    assert repair == (
        {"UserPromptSubmit", "PostToolUse"} if cursor else {startup}
    )


@pytest.mark.parametrize("cursor", [False, True])
def test_a_session_registered_midway_is_oriented_exactly_once(
    project: Path, cursor: bool
) -> None:
    # Hooks installed during a live conversation never see its startup
    # event; the next prompt (or Cursor's next tool result) orients it once.
    event = "PostToolUse" if cursor else "UserPromptSubmit"
    payload = (
        _cursor_payload(project, event="postToolUse") if cursor else _payload(project)
    )
    first = orient(event, payload, cursor=cursor)
    so.confirm_orientation_delivery(first)
    second = orient(event, payload, cursor=cursor)

    assert first is not None and so.ORIENTATION_HEADING in first
    assert second is None


@pytest.mark.parametrize(
    "executor,cursor,startup,repair",
    [
        ("claude-code", False, "UserPromptSubmit", {"UserPromptSubmit"}),
        ("codex", False, "SessionStart", {"UserPromptSubmit"}),
        ("cursor", True, "SessionStart", {"UserPromptSubmit", "PostToolUse"}),
    ],
)
def test_registry_keeps_each_harness_startup_and_repair_timing(
    executor, cursor, startup, repair
):
    assert session_orientation_event(cursor=cursor, executor=executor) == startup
    assert session_orientation_redelivery_events(cursor=cursor) == repair


def test_parallel_cursor_tool_hooks_deliver_the_block_once(project: Path) -> None:
    # Cursor runs parallel tool calls' postToolUse hooks at once. Each runs
    # in its own process or resident thread, so each starts with no claim.
    import contextvars
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    start = Barrier(4)
    payload = _cursor_payload(project, event="postToolUse")

    def hook() -> str | None:
        start.wait()
        return orient("PostToolUse", payload, cursor=True)

    with ThreadPoolExecutor(4) as pool:
        blocks = list(
            pool.map(lambda _: contextvars.Context().run(hook), range(4))
        )

    delivered = [block for block in blocks if block]
    assert len(delivered) == 1
    assert "NOTE:" not in delivered[0]


def test_a_killed_hooks_claim_expires_into_a_repair(project: Path, monkeypatch) -> None:
    # A hook the harness kills never settles; its claim must not silence the
    # session past that hook's own deadline.
    import time

    first = orient("UserPromptSubmit", _payload(project))
    delivery._request_claim.set(None)  # the killed request's context is gone
    assert orient("UserPromptSubmit", _payload(project)) is None

    later = time.monotonic() + delivery._LONGEST_CLAIM_SECONDS
    monkeypatch.setattr(delivery.time, "monotonic", lambda: later)
    repeat = orient("UserPromptSubmit", _payload(project))

    assert first is not None
    assert repeat is not None and repeat.startswith("NOTE:")


def test_a_claim_from_before_a_reboot_does_not_silence_the_session(
    project: Path, monkeypatch
) -> None:
    # A reboot restarts the monotonic clock, so an old deadline can be days
    # ahead. No live hook's deadline is further off than the largest budget.
    assert orient("UserPromptSubmit", _payload(project)) is not None
    monkeypatch.setattr(delivery.time, "monotonic", lambda: 5.0)
    attempt = delivery._attempt_marker("sess-abc")
    attempt.write_text(
        json.dumps({"state": "composing", "deadline_monotonic": 900_000.0})
    )

    repeat = so.orientation_for_hook(
        "UserPromptSubmit", _payload(project), deadline_monotonic=15.0
    )
    assert repeat is not None and repeat.startswith("NOTE:")


def test_a_busy_session_lock_names_why_delivery_was_not_recorded(
    project: Path, monkeypatch, capsys
) -> None:
    block = orient("UserPromptSubmit", _payload(project))
    monkeypatch.setattr(delivery, "_LOCK_TIMEOUT_SECONDS", 0.05)
    with delivery.FileLock(str(delivery._marker("session-orientation-sess-abc.lock"))):
        so.confirm_orientation_delivery(block)

    assert not delivery.orientation_delivered("sess-abc")
    warning = capsys.readouterr().err
    assert "orientation_delivery_lock_busy" in warning
    assert "yoke hook resident restart" in warning
