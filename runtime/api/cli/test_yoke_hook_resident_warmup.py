"""A cold resident loads the first turn before it answers any hook."""

from __future__ import annotations

import multiprocessing
import os
import threading
import time

import pytest

from runtime.api.cli.hook_transport_test_support import resident_test_paths
from runtime.api.cli.yoke_hook_resident_test_support import _request, _round_trip
from yoke_contracts.hook_runner.chain_registry import (
    SESSION_ORIENTATION_EVENT,
    SESSION_START_EVENT,
    chain_for,
)
from yoke_harness import hook_resident_warmup

_ORIENTATION = "## Yoke Orientation"
_HOOKS_PER_STEP = 4
_WARM_SECONDS = 1.5


def _serve_cold_resident(socket_path: str, lock_path: str, listening) -> None:
    """Listen first, then warm slowly, as a resident started by a hook does."""
    from yoke_harness.hook_resident import _ResidentServer

    warmed = threading.Event()

    def slow_first_turn_load() -> None:
        time.sleep(_WARM_SECONDS)
        warmed.set()

    hook_resident_warmup.preload_first_turn = slow_first_turn_load
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    server = _ResidentServer(socket_path, lock_fd)
    listening.send(server.loaded_revision)
    server.load_evaluator()

    def evaluate(event_name, _stdin, **_kwargs) -> int:
        # A first-turn evaluation that starts before the load finishes is the
        # cold path that missed the hook budget on native Windows.
        loaded = "warm" if warmed.is_set() else "cold"
        if event_name == SESSION_ORIENTATION_EVENT and warmed.is_set():
            print(f"{_ORIENTATION} ({loaded})")
        else:
            print(loaded)
        return 0

    server.evaluate_inprocess = evaluate
    try:
        while True:
            server.handle_request()
    finally:
        server.server_close()
        server.observations.close(drain_timeout=0.1)
        server.http_opener.close()
        os.close(lock_fd)


@pytest.fixture
def cold_resident(monkeypatch):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    with resident_test_paths(monkeypatch) as paths:
        process = context.Process(
            target=_serve_cold_resident,
            args=(str(paths.socket), str(paths.lock), child),
        )
        process.start()
        try:
            if not parent.poll(10):
                pytest.fail(f"resident did not start listening (exit={process.exitcode})")
            yield str(paths.socket), parent.recv()
        finally:
            process.terminate()
            process.join(timeout=5)


def test_hooks_that_reach_a_cold_resident_wait_for_one_warm_load(cold_resident) -> None:
    """Session start and first prompt, four hooks each, all answered warm."""
    socket_path, revision = cold_resident
    answers: list[tuple[str, dict, float]] = []
    lock = threading.Lock()

    def call(event_name: str) -> None:
        request = _request(event_name, cwd=os.getcwd(), revision=revision)
        response = _round_trip(socket_path, request)
        with lock:
            answers.append((event_name, response, request.deadline_monotonic))

    def step(event_name: str) -> list[threading.Thread]:
        threads = [
            threading.Thread(target=call, args=(event_name,))
            for _ in range(_HOOKS_PER_STEP)
        ]
        for thread in threads:
            thread.start()
        return threads

    threads = step(SESSION_START_EVENT)
    time.sleep(0.3)
    threads += step(SESSION_ORIENTATION_EVENT)
    for thread in threads:
        thread.join(timeout=20)
    finished = time.monotonic()

    assert len(answers) == 2 * _HOOKS_PER_STEP, answers
    for event_name, response, deadline in answers:
        assert response.get("status") == "ok", response
        stdout = response.get("stdout", "")
        assert "cold" not in stdout, (event_name, stdout)
        if event_name == SESSION_ORIENTATION_EVENT:
            assert _ORIENTATION in stdout, stdout
        assert finished < deadline, "a queued hook outlived its own budget"


def test_first_turn_modules_cover_both_chains_and_orientation() -> None:
    modules = hook_resident_warmup.first_turn_modules()
    for event_name in (SESSION_START_EVENT, SESSION_ORIENTATION_EVENT):
        assert set(chain_for(event_name)) <= set(modules)
    assert "yoke_core.domain.session_orientation" in modules
    assert "yoke_cli.config.setup_facts_summary" in modules
    assert len(modules) == len(set(modules))


def test_a_failed_warm_up_import_is_reported_and_left_to_the_request(
    monkeypatch, capsys
) -> None:
    monkeypatch.setattr(
        hook_resident_warmup, "first_turn_modules", lambda: ("yoke_absent_module",)
    )
    hook_resident_warmup.preload_first_turn()

    log = capsys.readouterr().err
    assert "could not import yoke_absent_module (ModuleNotFoundError" in log
    assert "will name the failure and its recovery" in log


def test_simultaneous_first_turn_hooks_on_a_warm_resident_get_orientation(
    cold_resident,
) -> None:
    """A kept-warm resident answers sessionStart and the first prompt together.

    Cursor Agents creates the chat on the first submit, so both events fire at
    once. With the resident already warm, neither waits for a load.
    """
    socket_path, revision = cold_resident
    time.sleep(_WARM_SECONDS + 0.5)  # what the relay's keep-warm provides
    answers: list[tuple[str, dict, float]] = []
    lock = threading.Lock()

    def call(event_name: str) -> None:
        started = time.monotonic()
        response = _round_trip(
            socket_path, _request(event_name, cwd=os.getcwd(), revision=revision)
        )
        with lock:
            answers.append((event_name, response, time.monotonic() - started))

    threads = [
        threading.Thread(target=call, args=(event_name,))
        for event_name in (SESSION_START_EVENT, SESSION_ORIENTATION_EVENT)
        for _ in range(_HOOKS_PER_STEP)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)

    assert len(answers) == 2 * _HOOKS_PER_STEP, answers
    for event_name, response, waited in answers:
        assert response.get("status") == "ok", response
        assert "cold" not in response.get("stdout", ""), (event_name, response)
        assert waited < _WARM_SECONDS, (event_name, waited)
    prompts = [r for e, r, _ in answers if e == SESSION_ORIENTATION_EVENT]
    assert all(_ORIENTATION in r.get("stdout", "") for r in prompts), prompts
