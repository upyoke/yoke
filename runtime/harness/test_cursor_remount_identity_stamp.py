"""Client identity stamping for quiet remounts and live second windows."""

from __future__ import annotations

import json

import pytest

from yoke_contracts.session_identity import AMBIENT_ENV_VARS
from yoke_contracts.cursor_remount_expect import (
    REMOUNT_REFUSAL_PAYLOAD_FIELD,
    write_remount_expect,
)
from yoke_contracts.cursor_session_map import (
    CURSOR_SESSION_MAP_DIR_NAME,
    recorded_session_id_for_conversation,
)
from yoke_harness.hooks.identity_stamp import record_then_stamp
from yoke_harness.hooks.relay_identity_guard import refuse_unstamped_relay


HOLDER = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
REMAPPED = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


def _install_holder_lookup(monkeypatch) -> None:
    class _Resp:
        success = True
        result = {"holder": {"session_id": HOLDER}}

    import yoke_cli.commands._helpers as helpers
    import yoke_cli.transport.dispatcher as disp

    monkeypatch.setattr(helpers, "ensure_handlers_loaded", lambda: None)
    monkeypatch.setattr(helpers, "item_target", lambda *_a, **_k: {})
    monkeypatch.setattr(disp, "build_actor", lambda **_k: {})
    monkeypatch.setattr(disp, "call_dispatcher", lambda **_k: _Resp())


def _payload(tmp_path) -> dict:
    return {
        "session_id": REMAPPED,
        "conversation_id": REMAPPED,
        "workspace_roots": [str(tmp_path / "repo" / ".worktrees" / "YOK-9")],
        "tool_name": "Write",
    }


def _prepare(tmp_path, monkeypatch):
    home = tmp_path / "home"
    map_dir = home / CURSOR_SESSION_MAP_DIR_NAME
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    for name in AMBIENT_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    write_remount_expect(map_dir, HOLDER, HOLDER)
    _install_holder_lookup(monkeypatch)
    return map_dir, _payload(tmp_path)


def test_silent_remount_keeps_client_stamp_continuity(tmp_path, monkeypatch) -> None:
    map_dir, payload = _prepare(tmp_path, monkeypatch)
    started = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    )
    assert started["session_id"] == HOLDER
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) is None

    stamped = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "PreToolUse")
    )
    assert stamped["session_id"] == HOLDER
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) == HOLDER


def test_live_second_window_is_refused_with_holder_and_lane(
    tmp_path,
    monkeypatch,
) -> None:
    map_dir, payload = _prepare(tmp_path, monkeypatch)
    record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    write_remount_expect(map_dir, HOLDER, HOLDER)
    refused = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "PreToolUse")
    )
    assert refused["session_id"] == REMAPPED
    assert refused[REMOUNT_REFUSAL_PAYLOAD_FIELD]["holder_session_id"] == HOLDER
    message = refuse_unstamped_relay(refused)
    assert message is not None
    assert HOLDER in message
    assert "YOK-9" in message


def _fresh_lane(tmp_path, monkeypatch, response) -> tuple:
    home = tmp_path / "home"
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    for name in AMBIENT_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    import yoke_cli.commands._helpers as helpers
    import yoke_cli.transport.dispatcher as disp

    monkeypatch.setattr(helpers, "ensure_handlers_loaded", lambda: None)
    monkeypatch.setattr(helpers, "item_target", lambda *_a, **_k: {})
    monkeypatch.setattr(disp, "build_actor", lambda **_k: {})
    monkeypatch.setattr(disp, "call_dispatcher", response)
    return home / CURSOR_SESSION_MAP_DIR_NAME, _payload(tmp_path)


def _holder(holder):
    class _Resp:
        success = True
        result = {"holder": holder}

    return lambda **_k: _Resp()


def _unreachable(**_k):
    raise OSError("control plane unreachable")


def _malformed(**_k):
    class _Resp:
        success = True
        result = {"holder": {"claim_id": 7}}

    return _Resp()


def _failed(**_k):
    class _Resp:
        success = False
        result = None

    return _Resp()


@pytest.mark.parametrize(
    "response",
    [_holder(None), _holder({"session_id": HOLDER})],
    ids=["authoritative-no-holder", "known-holder-without-remount-receipt"],
)
@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit", "PreToolUse"])
def test_fresh_lane_conversation_is_its_own_session(
    tmp_path, monkeypatch, response, event
) -> None:
    """A fresh cursor-agent in a lane registers instead of being refused."""
    map_dir, payload = _fresh_lane(tmp_path, monkeypatch, response)
    stamped = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", event)
    )
    assert stamped["session_id"] == REMAPPED
    assert stamped["identity_stamped"] is True
    assert REMOUNT_REFUSAL_PAYLOAD_FIELD not in stamped
    assert refuse_unstamped_relay(stamped) is None
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) == REMAPPED


@pytest.mark.parametrize(
    "response",
    [_unreachable, _failed, _malformed],
    ids=["lookup-raised", "lookup-unsuccessful", "malformed-holder"],
)
def test_lane_conversation_stays_refused_without_authoritative_evidence(
    tmp_path, monkeypatch, response
) -> None:
    map_dir, payload = _fresh_lane(tmp_path, monkeypatch, response)
    stamped = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    )
    assert stamped["session_id"] == ""
    assert refuse_unstamped_relay(stamped) is not None
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) is None


def test_pending_remount_is_not_self_mapped(tmp_path, monkeypatch) -> None:
    map_dir, payload = _fresh_lane(tmp_path, monkeypatch, _holder({"session_id": HOLDER}))
    write_remount_expect(map_dir, HOLDER, HOLDER)
    started = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    )
    assert started["session_id"] == HOLDER  # observation window, no durable alias
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) is None


def test_self_mapped_lane_conversation_still_folds_on_proven_remount(
    tmp_path, monkeypatch
) -> None:
    map_dir, payload = _fresh_lane(tmp_path, monkeypatch, _holder({"session_id": HOLDER}))
    record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) == REMAPPED
    write_remount_expect(map_dir, HOLDER, HOLDER)
    record_then_stamp(dict(payload), json.dumps(payload), "cursor", "SessionStart")
    stamped = json.loads(
        record_then_stamp(dict(payload), json.dumps(payload), "cursor", "PreToolUse")
    )
    assert stamped["session_id"] == HOLDER
    assert recorded_session_id_for_conversation(map_dir, REMAPPED) == HOLDER


def test_remount_decision_marks_only_a_verified_missing_receipt(tmp_path) -> None:
    from yoke_contracts.cursor_remount_expect import (
        REMOUNT_ABSENT,
        observe_remount_candidate,
    )

    missing = observe_remount_candidate(tmp_path, HOLDER, REMAPPED)
    assert missing.outcome == REMOUNT_ABSENT and missing.receipt_absent
    unsafe = observe_remount_candidate(tmp_path, HOLDER, "not a safe id")
    assert unsafe.outcome == REMOUNT_ABSENT and not unsafe.receipt_absent
    write_remount_expect(tmp_path, HOLDER, REMAPPED)
    own = observe_remount_candidate(tmp_path, HOLDER, REMAPPED)
    assert own.outcome == REMOUNT_ABSENT and not own.receipt_absent
