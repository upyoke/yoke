"""Resident hook protocol, isolation, routing, and recovery coverage."""

from __future__ import annotations

from runtime.api.cli.yoke_hook_resident_test_support import (
    _request as _request,
    _round_trip as _round_trip,
)


import io
import json
import multiprocessing
import os
import subprocess
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from unittest.mock import Mock

import pytest

from runtime.api.cli.hook_transport_test_support import resident_test_paths

from yoke_cli.commands.adapters import hook_inprocess, hooks
from yoke_cli.hook_resident_client import ResidentUnavailable
from yoke_contracts.hook_resident_routing import is_read_only_tool_event
from yoke_contracts.hook_runner.hook_ordering import event_types
from yoke_harness.hook_resident_observations import MESSAGE_PROBE_INTERVAL_SECONDS

_CONCURRENT_ADMISSION_REQUESTS = 5


def _admission_evaluator(server):
    def check_in_flight():
        with server.state_lock:
            assert server.active_requests == _CONCURRENT_ADMISSION_REQUESTS

    admitted = threading.Barrier(
        _CONCURRENT_ADMISSION_REQUESTS, action=check_in_flight, timeout=8
    )

    def evaluate(_event, _stdin, **_kwargs) -> int:
        admitted.wait()
        return 0

    return evaluate


def _context_evaluator(barrier: threading.Barrier):
    def evaluate(_event, _stdin, **_kwargs) -> int:
        barrier.wait(timeout=5)
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                "import json,os;print(json.dumps([os.getcwd(),os.getenv('MARK')]))",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        print(
            json.dumps(
                {
                    "cwd": os.getcwd(),
                    "mark": os.environ.get("MARK"),
                    "pid": os.getpid(),
                    "ppid": os.getppid(),
                    "child": json.loads(child.stdout),
                }
            )
        )
        return 0

    return evaluate


def _serve_test_resident(socket_path: str, lock_path: str, ready, mode: str) -> None:
    from yoke_harness.hook_resident import _ResidentServer

    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    server = _ResidentServer(socket_path, lock_fd)
    server.load_evaluator()
    if mode == "context":
        server.evaluate_inprocess = _context_evaluator(threading.Barrier(2))
    elif mode == "admission":
        server.evaluate_inprocess = _admission_evaluator(server)
    ready.send(server.loaded_revision)
    try:
        while True:
            server.handle_request()
    finally:
        server.server_close()
        server.observations.close(drain_timeout=0.1)
        server.http_opener.close()
        os.close(lock_fd)


@pytest.fixture
def resident_process(monkeypatch):
    processes = []
    contexts = []

    def start(mode: str = "actual"):
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe(duplex=False)
        paths_context = resident_test_paths(monkeypatch)
        paths = paths_context.__enter__()
        contexts.append(paths_context)
        socket_path = str(paths.socket)
        process = context.Process(
            target=_serve_test_resident,
            args=(socket_path, str(paths.lock), child, mode),
        )
        process.start()
        if not parent.poll(10):
            process.terminate()
            process.join(timeout=5)
            pytest.fail(
                f"resident child did not report readiness (exit={process.exitcode})"
            )
        revision = parent.recv()
        processes.append(process)
        return socket_path, revision

    yield start
    for process in processes:
        if process.is_alive():
            process.terminate()
        process.join(timeout=5)
    for paths_context in reversed(contexts):
        paths_context.__exit__(None, None, None)


@pytest.mark.windows
def test_resident_dry_run_matches_inprocess_for_every_hook_event(
    resident_process,
    tmp_path,
) -> None:
    socket_path, revision = resident_process()
    for event_name in event_types():
        payload = _request(
            event_name,
            cwd=str(tmp_path),
            revision=revision,
            dry_run=True,
        )
        expected_stdout = io.StringIO()
        expected_stderr = io.StringIO()
        with redirect_stdout(expected_stdout), redirect_stderr(expected_stderr):
            expected_code = hook_inprocess.evaluate_inprocess(
                event_name,
                payload.stdin,
                dry_run=True,
                cursor_invocation=False,
                deadline_monotonic=payload.deadline_monotonic,
            )
        actual = _round_trip(socket_path, payload)
        assert actual == {
            "status": "ok",
            "stdout": expected_stdout.getvalue(),
            "stderr": expected_stderr.getvalue(),
            "exit_code": expected_code,
        }


def test_resident_isolates_concurrent_process_contexts(
    resident_process,
    tmp_path,
) -> None:
    socket_path, revision = resident_process("context")
    requests = []
    for index in (1, 2):
        cwd = tmp_path / f"caller-{index}"
        cwd.mkdir()
        environment = dict(os.environ, MARK=f"request-{index}")
        requests.append(
            _request(
                "SessionStart",
                cwd=str(cwd),
                revision=revision,
                environment=environment,
            )
        )
    results: list[dict] = []
    threads = [
        threading.Thread(
            target=lambda value=request: results.append(_round_trip(socket_path, value))
        )
        for request in requests
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert len(results) == 2
    contexts = [json.loads(result["stdout"]) for result in results]
    assert {item["mark"] for item in contexts} == {"request-1", "request-2"}
    assert {item["pid"] for item in contexts} == {41001}
    assert {item["ppid"] for item in contexts} == {41000}
    assert {tuple(item["child"]) for item in contexts} == {
        (str(tmp_path / "caller-1"), "request-1"),
        (str(tmp_path / "caller-2"), "request-2"),
    }


def test_revision_change_requests_resident_reexec(resident_process, tmp_path) -> None:
    socket_path, revision = resident_process()
    request = _request(
        "SessionStart",
        cwd=str(tmp_path),
        revision=f"different-{revision}",
    )
    response = _round_trip(socket_path, request)
    assert response["status"] == "restart"
    # Both revisions ride the handshake so a stuck upgrade is readable.
    assert response["loaded_revision"] == revision
    assert response["requested_revision"] == f"different-{revision}"


def test_a_request_without_a_deadline_is_refused_after_the_handshake(
    resident_process, tmp_path
) -> None:
    socket_path, revision = resident_process()
    request = _request("SessionStart", cwd=str(tmp_path), revision=revision)
    older = replace(request, deadline_monotonic=None)

    refused = _round_trip(socket_path, older)
    assert refused["code"] == "YOKE_HOOK_RESIDENT_PROTOCOL_ERROR"
    for named in ("deadline_monotonic", "yoke update", "yoke hook resident restart"):
        assert named in refused["detail"]
    # An older client of another revision still gets the upgrade handshake.
    other = replace(older, revision=f"different-{revision}")
    assert _round_trip(socket_path, other)["status"] == "restart"


@pytest.mark.parametrize("tool", ["Read", "Grep", "Glob", "WebSearch"])
def test_guard_free_tool_events_are_local_candidates(tool: str) -> None:
    for event_name in ("PreToolUse", "PostToolUse", "PostToolUseFailure"):
        payload = json.dumps({"tool_name": tool, "session_id": "s1"})
        assert is_read_only_tool_event(event_name, payload)


@pytest.mark.parametrize("tool", ["Bash", "Write", "Edit", "Monitor"])
def test_guarded_tools_remain_relayed(tool: str) -> None:
    payload = json.dumps({"tool_name": tool, "session_id": "s1"})
    assert not is_read_only_tool_event("PreToolUse", payload)
    assert not is_read_only_tool_event("PostToolUse", payload)


def test_client_falls_back_with_named_reason(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("YOKE_HOOK_TOTAL_TIMEOUT_MS", "10000")
    # A fresh hook process: its whole budget is still ahead of it.
    monkeypatch.setattr("yoke_cli.hook_client_wall._process_age", lambda: 0.0)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    def unavailable(*_args, **_kwargs):
        raise ResidentUnavailable(
            "YOKE_HOOK_RESIDENT_UNREACHABLE",
            "test socket unavailable",
            log_path=tmp_path / "resident.log",
        )

    captured = {}
    monkeypatch.setattr(
        "yoke_cli.hook_resident_client.evaluate_with_resident",
        unavailable,
    )
    monkeypatch.setattr(
        hooks,
        "_evaluate_inprocess",
        lambda *args, **kwargs: (
            captured.update(kwargs, budget=os.environ["YOKE_HOOK_TOTAL_TIMEOUT_MS"])
            or 7
        ),
    )
    assert hooks.hook_evaluate(["PreToolUse"]) == 7
    assert captured["fallback_reason"] == "YOKE_HOOK_RESIDENT_UNREACHABLE"
    assert "using canonical in-process fallback" in capsys.readouterr().err
    # The fallback evaluates inside what is left of this process's budget,
    # and the process's own setting is restored afterwards.
    assert 0 < int(captured["budget"]) <= 10000
    assert os.environ["YOKE_HOOK_TOTAL_TIMEOUT_MS"] == "10000"


def test_message_probe_interval_is_bounded() -> None:
    from yoke_harness.hook_resident import _ResidentServer

    server = object.__new__(_ResidentServer)
    server.probe_lock = threading.Lock()
    server.last_message_probes = {}
    server.http_opener = Mock()
    server.http_opener.observation_batch_supported.return_value = True
    assert not server.should_evaluate_locally("session-1")
    server.mark_message_probe("session-1")
    assert server.should_evaluate_locally("session-1")
    server.last_message_probes["session-1"] -= MESSAGE_PROBE_INTERVAL_SECONDS + 1
    assert not server.should_evaluate_locally("session-1")
    server.http_opener.observation_batch_supported.return_value = False
    server.mark_message_probe("session-1")
    assert not server.should_evaluate_locally("session-1")


def test_concurrent_hooks_are_admitted_without_a_serial_wait(
    resident_process,
) -> None:
    """Five real protocol requests must reach the evaluator together."""
    socket_path, revision = resident_process("admission")
    responses: list[dict] = []
    lock = threading.Lock()

    def call() -> None:
        response = _round_trip(
            socket_path,
            _request("PreToolUse", cwd=os.getcwd(), revision=revision),
        )
        with lock:
            responses.append(response)

    threads = [
        threading.Thread(target=call) for _ in range(_CONCURRENT_ADMISSION_REQUESTS)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert len(responses) == _CONCURRENT_ADMISSION_REQUESTS
    assert all(
        response.get("status") == "ok" and response.get("exit_code") == 0
        for response in responses
    ), responses
