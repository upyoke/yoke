"""Tests for local delegation and HTTPS relay in ``yoke hook evaluate``."""

from __future__ import annotations

from runtime.api.cli.yoke_operations_cli_hooks_test_support import (
    _FakeResponse as _FakeResponse,
)


import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from uuid import UUID

import pytest

from runtime.api.cli.hook_relay_test_support import (
    local_subset as local_subset,
    https_connection as https_connection,
    _RESOLVE,
    _HOME_FACT,
)  # noqa: F401

from yoke_cli.commands.adapters import hooks as hooks_adapter
from yoke_cli.main import main as cli_main
from yoke_contracts.hook_budget import TOTAL_TIMEOUT_DEFAULT_MS
from yoke_cli.transport.https import TransportError


def test_hook_evaluate_dry_run_delegates_flag_and_skips_transport(
    monkeypatch,
) -> None:
    def _boom() -> None:
        raise AssertionError("--dry-run must never resolve transport")

    monkeypatch.setattr(_RESOLVE, _boom)
    with patch(
        "yoke_harness.hooks.relay.evaluate_hook_event",
        return_value=0,
    ) as hook_main:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = cli_main(["hook", "evaluate", "Stop", "--dry-run"])

    assert rc == 0
    hook_main.assert_called_once_with("Stop", dry_run=True, stdin_data="")


def test_hook_evaluate_missing_event_returns_two() -> None:
    with patch("yoke_harness.hooks.relay.evaluate_hook_event") as hook_main:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = cli_main(["hook", "evaluate"])

    assert rc == 2
    hook_main.assert_not_called()


def test_hook_evaluate_https_posts_contract_and_relays(
    monkeypatch,
    capsys,
    https_connection,
) -> None:
    raw_stdin = '{"tool_name":"Bash","tool_input":{"command":"cat \'/home/ref.md\'"}}'
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw_stdin))
    monkeypatch.setenv("YOKE_SESSION_ID", "sid-stamped")
    monkeypatch.setenv("YOKE_HOOK_AGENT_TYPE", "engineer")
    monkeypatch.setattr(
        "yoke_harness.hooks.relay.detect_executor",
        lambda: "claude-code",
    )
    captured: dict = {}

    def fake_urlopen(request, timeout=None):
        captured["request"] = request
        captured["timeout"] = timeout
        return _FakeResponse(
            json.dumps(
                {
                    "hook_schema": 1,
                    "stdout": "DENY: blocked by policy",
                    "exit_code": 2,
                    "wait_ms": 41,
                    "degraded": [],
                    "outcome": "denied",
                }
            ).encode("utf-8")
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    rc = cli_main(["hook", "evaluate", "PreToolUse"])
    request = captured["request"]
    assert request.full_url == "https://env.example/v1/hooks/evaluate"
    assert request.get_header("Authorization") == "Bearer tok"
    body = json.loads(request.data.decode("utf-8"))
    assert body["hook_schema"] == 1
    assert body["event_name"] == "PreToolUse"
    hook_stdin = json.loads(body["stdin"])
    metadata = hook_stdin.pop("yoke_hook_evaluator")
    timing_id = metadata.pop("client_timing_id")
    assert str(UUID(timing_id)) == timing_id
    # The relay hand-off stamps the hook's age since its client started.
    age = metadata.pop("hook_age_ms")
    assert isinstance(age, int) and age >= 0
    assert metadata == {"evaluator": "inprocess", "warm_duration_ms": 0}
    assert hook_stdin == dict(
        json.loads(raw_stdin),
        session_id="sid-stamped",
        identity_stamped=True,
        subagent_execution=True,
        # The client names the shell the command is written for.
        yoke_shell_kind="bash",
    )
    assert body["executor"] == "claude-code"
    assert body["agent_type"] == "engineer"
    assert body["payload_extra"] == _HOME_FACT
    assert "entrypoint" in body
    assert "model" not in body, "tool-call relays never pay the transcript read"
    assert 0 < body["deadline_ms"] <= TOTAL_TIMEOUT_DEFAULT_MS
    assert 0 < captured["timeout"] <= TOTAL_TIMEOUT_DEFAULT_MS / 1000
    out = capsys.readouterr()
    assert out.err == "yoke (PreToolUse): DENY: blocked by policy\n"
    assert rc == 2


def test_hook_evaluate_https_writes_client_anchor_before_relay(
    monkeypatch,
    https_connection,
) -> None:
    # Relayed hooks never run the local runner, so the relay itself must
    # bind the payload session to THIS machine's process ancestry — the
    # server cannot (the caller's process tree is not the server's).
    raw_stdin = json.dumps(
        {
            "tool_name": "Bash",
            "session_id": "s-relay-anchor",
            "transcript_path": "/t/relay.jsonl",
        }
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(raw_stdin))
    recorded: list[tuple] = []
    monkeypatch.setattr(
        "yoke_harness.hooks.relay.record_session_anchor",
        lambda sid, transcript_path="", **_k: recorded.append((sid, transcript_path)),
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: _FakeResponse(
            json.dumps(
                {
                    "hook_schema": 1,
                    "stdout": "",
                    "exit_code": 0,
                    "wait_ms": 1,
                    "degraded": [],
                    "outcome": "completed",
                }
            ).encode("utf-8")
        ),
    )
    rc = cli_main(["hook", "evaluate", "PreToolUse"])
    assert rc == 0
    assert recorded == [("s-relay-anchor", "/t/relay.jsonl")]


def test_hook_evaluate_https_session_start_prunes_client_anchors(
    monkeypatch,
    https_connection,
) -> None:
    from yoke_harness.hooks import relay

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"session_id": "s-start"}'))
    calls: list[str] = []
    monkeypatch.setattr(
        relay, "prune_stale_session_anchors", lambda: calls.append("prune")
    )
    monkeypatch.setattr(
        relay, "record_session_anchor", lambda *_a, **_k: calls.append("record")
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: _FakeResponse(
            json.dumps(
                {
                    "hook_schema": 1,
                    "stdout": "",
                    "exit_code": 0,
                    "wait_ms": 1,
                    "degraded": [],
                    "outcome": "completed",
                }
            ).encode("utf-8")
        ),
    )
    assert cli_main(["hook", "evaluate", "SessionStart"]) == 0
    assert calls == ["prune", "record"]


def test_hook_evaluate_https_anchor_failure_never_breaks_relay(
    monkeypatch,
    https_connection,
) -> None:
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO('{"tool_name": "Bash", "session_id": "s-x"}'),
    )

    def _boom(*_a, **_k):
        raise RuntimeError("anchor write exploded")

    monkeypatch.setattr(
        "yoke_harness.hooks.relay.record_session_anchor",
        _boom,
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: _FakeResponse(
            json.dumps(
                {
                    "hook_schema": 1,
                    "stdout": "ok",
                    "exit_code": 0,
                    "wait_ms": 1,
                    "degraded": [],
                    "outcome": "completed",
                }
            ).encode("utf-8")
        ),
    )
    assert cli_main(["hook", "evaluate", "PreToolUse"]) == 0


def test_hook_evaluate_https_sessionless_payload_writes_no_anchor(
    monkeypatch,
    https_connection,
) -> None:
    monkeypatch.setattr(
        sys,
        "stdin",
        io.StringIO('{"tool_name": "Bash"}'),
    )
    monkeypatch.setattr(
        "yoke_harness.hooks.relay.record_session_anchor",
        lambda *_a, **_k: pytest.fail("sessionless payload must not anchor"),
    )
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *_a, **_k: _FakeResponse(
            json.dumps(
                {
                    "hook_schema": 1,
                    "stdout": "",
                    "exit_code": 0,
                    "wait_ms": 1,
                    "degraded": [],
                    "outcome": "completed",
                }
            ).encode("utf-8")
        ),
    )
    assert cli_main(["hook", "evaluate", "PreToolUse"]) == 0


def test_hook_evaluate_half_configured_https_degrades_to_noop(
    monkeypatch,
    capsys,
) -> None:
    def _raise() -> None:
        raise TransportError("env 'prod' declares https transport but no api_url")

    monkeypatch.setattr(_RESOLVE, _raise)
    with patch("yoke_harness.hooks.relay.evaluate_hook_event") as hook_main:
        rc = cli_main(["hook", "evaluate", "SessionStart"])

    out = capsys.readouterr()
    assert rc == 0 and "NOT being enforced" in out.err
    assert "hook_authority_unavailable" in json.loads(out.out)["systemMessage"]
    hook_main.assert_not_called()


def test_hook_evaluate_refreshes_detached_resume_custody(monkeypatch) -> None:
    touched = []
    monkeypatch.setattr(
        "yoke_cli.commands.adapters.hook_inprocess._touch_detached_resume",
        lambda: touched.append(True),
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    monkeypatch.setattr(
        _RESOLVE,
        lambda: (_ for _ in ()).throw(TransportError("not configured")),
    )

    assert hooks_adapter.hook_evaluate(["Stop"]) == 0
    assert touched == [True]
