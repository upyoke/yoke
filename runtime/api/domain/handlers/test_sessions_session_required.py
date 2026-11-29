"""Session handlers without a session id refuse with a recovery step."""

from __future__ import annotations

import pytest
from yoke_contracts.api.function_call import (
    ActorContext,
    FunctionCallRequest,
    TargetRef,
)

from yoke_core.domain.handlers import (
    sessions_begin,
    sessions_identity,
    sessions_orchestration,
)


@pytest.mark.parametrize(
    "handler,payload",
    [
        (sessions_begin.handle_begin, {
            "executor": "claude-code", "provider": "anthropic",
            "requested_model": "m", "workspace": "/w", "project_id": 1,
        }),
        (sessions_identity.handle_identity, {}),
        (sessions_orchestration.handle_touch, {}),
        (sessions_orchestration.handle_checkpoint, {"step": 1, "action": "a", "chainable": False}),
        (sessions_orchestration.handle_checkpoint_read, {}),
    ],
)
def test_missing_session_id_names_recovery(handler, payload):
    request = FunctionCallRequest(
        function="sessions.test",
        actor=ActorContext(actor_id="2", session_id=""),
        target=TargetRef(kind="global"),
        payload=payload,
    )

    outcome = handler(request)

    assert outcome.error is not None
    assert outcome.error.code == "session_required"
    assert "--session-id SESSION_ID" in outcome.error.message
