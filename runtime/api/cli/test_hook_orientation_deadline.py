"""An evaluation that outlives its hook cannot retire or disturb Orientation.

The resident keeps evaluating after its client's budget ends. A block that
finishes then reached nobody, so it must not be recorded as delivered, must
not hold the session's claim, and must not change a newer request's claim.

Only the hosted or local route is stubbed, so a test decides when one
evaluation ends. The client, the resident process and the markers are real.
"""

from __future__ import annotations

import contextvars
import io
import json
import multiprocessing
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime.api.cli.hook_transport_test_support import resident_test_paths
from yoke_cli import hook_resident_client as client
from yoke_cli.commands.adapters import hooks
from yoke_contracts import hook_resident_paths
from yoke_contracts.hook_budget import TOTAL_TIMEOUT_DEFAULT_MS, TOTAL_TIMEOUT_ENV
from yoke_core.domain import session_orientation_delivery as delivery

HEADING = "## Yoke Orientation"
SESSION = "sess-late"
WAIT_SECONDS = 20.0

pytestmark = [pytest.mark.windows, pytest.mark.usefixtures("bound_project_context")]

ROUTES = pytest.mark.parametrize("route", ["hosted", "local"])
# How long each client waits before giving up. The resident claims a request
# within 0.11-0.17 s on a developer machine running six tests at once; this
# leaves over twenty times that for a loaded CI runner.
CLIENT_WAIT_SECONDS = 4.0
DEFAULT_BUDGET_SECONDS = TOTAL_TIMEOUT_DEFAULT_MS / 1000
# (budget setting, how long ago the hook process started): each leaves the
# client CLIENT_WAIT_SECONDS to wait, from the default and a shortened budget.
BUDGETS = pytest.mark.parametrize(
    "budget_ms,age",
    [
        (None, DEFAULT_BUDGET_SECONDS - CLIENT_WAIT_SECONDS),
        (str(int(CLIENT_WAIT_SECONDS * 1000)), 0.0),
    ],
    ids=["default", "shortened"],
)


def _wait_for(path: Path) -> None:
    ends = time.monotonic() + WAIT_SECONDS
    while not path.exists():
        assert time.monotonic() < ends, f"{path.name} never appeared"
        time.sleep(0.01)


def _route(patch, route: str, evaluate) -> None:
    """Send every hook through *evaluate* on the hosted or the local route."""
    connection = SimpleNamespace() if route == "hosted" else None
    patch(
        "yoke_contracts.hook_runner.folder_scope.folder_scope",
        lambda *_a, **_k: "registered",
    )
    patch(
        "yoke_cli.transport.https.resolve_https_connection", lambda: connection
    )
    if route == "hosted":
        patch(
            "yoke_harness.hooks.relay.relay_hook_event",
            lambda event, _connection, **kwargs: evaluate(event, **kwargs),
        )
        return
    module = "yoke_cli.commands.adapters.hook_inprocess"
    patch(f"{module}._active_local_universe", lambda: True)
    patch(
        f"{module}._evaluate_local_universe_hook",
        lambda event, stdin_data, **kwargs: evaluate(
            event, stdin_data=stdin_data, **kwargs
        ),
    )


def _print_context(event: str, extra_context: str) -> int:
    from yoke_harness.hooks.decision_render import render_context_stdout

    sys.stdout.write(render_context_stdout(extra_context, event))
    return 0


def _held_route(event: str, *, stdin_data: str, extra_context: str, **_kwargs) -> int:
    """Evaluate when the test says so, if this request names a gate."""
    gate = json.loads(stdin_data).get("test_gate")
    if gate:
        Path(gate + ".started").touch()
        _wait_for(Path(gate + ".release"))
    return _print_context(event, extra_context)


def _serve(socket_path: str, lock_path: str, route: str, ready) -> None:
    from importlib import import_module

    def patch(target: str, value) -> None:
        module, name = target.rsplit(".", 1)
        setattr(import_module(module), name, value)

    from yoke_harness.hook_resident import _ResidentServer

    patch(
        "yoke_core.domain.project_scratch_identity.resolve_project_namespace",
        lambda ref: "1" if ref == "yoke" else ref,
    )
    _route(patch, route, _held_route)
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    server = _ResidentServer(socket_path, lock_fd)
    server.load_evaluator()
    evaluate = server.evaluate

    def evaluate_then_report(request):
        try:
            return evaluate(request)
        finally:
            gate = json.loads(request.stdin).get("test_gate")
            if gate:
                Path(gate + ".finished").touch()

    server.evaluate = evaluate_then_report
    ready.send(True)
    while True:
        server.handle_request()


@pytest.fixture
def session(monkeypatch, tmp_path):
    """One Claude session in a managed project, with its own marker store."""
    (tmp_path / "project" / ".yoke").mkdir(parents=True)
    monkeypatch.setenv("YOKE_SCRATCH_ROOT", str(tmp_path / "scratch"))
    monkeypatch.setenv("YOKE_EXECUTOR", "claude-code")
    monkeypatch.delenv("YOKE_HOOK_TOTAL_TIMEOUT_MS", raising=False)
    delivery._request_claim.set(None)

    def payload(gate: Path | None = None) -> str:
        return json.dumps(
            {
                "session_id": SESSION,
                "cwd": str(tmp_path / "project"),
                "hook_event_name": "UserPromptSubmit",
                **({"test_gate": str(gate)} if gate else {}),
            }
        )

    return payload


@pytest.fixture
def resident(monkeypatch, session):
    """Start a real resident process on one route and point the client at it."""
    processes = []
    with resident_test_paths(monkeypatch) as paths:
        monkeypatch.setattr(hook_resident_paths, "resident_paths", lambda: paths)

        def start(route: str) -> None:
            context = multiprocessing.get_context("spawn")
            parent, child = context.Pipe(duplex=False)
            process = context.Process(
                target=_serve,
                args=(str(paths.socket), str(paths.lock), route, child),
            )
            process.start()
            processes.append(process)
            assert parent.poll(WAIT_SECONDS), "the resident never became ready"

        yield start
        for process in processes:
            process.terminate()
            process.join(timeout=5)


def _hook(stdin_data: str, age: float = 0.0) -> str:
    return client.evaluate_with_resident(
        "UserPromptSubmit",
        stdin_data,
        client_started_monotonic=time.monotonic() - age,
    ).stdout


def _time_out(monkeypatch, session, gate: Path, budget_ms: str | None, age: float):
    """Run hook A until its client gives up; its evaluation stays held."""
    with monkeypatch.context() as patch:
        if budget_ms:
            patch.setenv("YOKE_HOOK_TOTAL_TIMEOUT_MS", budget_ms)
        with pytest.raises(client.ResidentUnavailable) as raised:
            _hook(session(gate), age)
    assert raised.value.code == "YOKE_HOOK_RESIDENT_TIMEOUT"
    assert Path(f"{gate}.started").exists(), "A never claimed the attempt"


def _finish(gate: Path) -> None:
    Path(f"{gate}.release").touch()
    _wait_for(Path(f"{gate}.finished"))


@ROUTES
@BUDGETS
def test_an_evaluation_that_outlives_its_client_is_not_delivered(
    monkeypatch, tmp_path, session, resident, route, budget_ms, age
) -> None:
    resident(route)
    late = tmp_path / "late"
    _time_out(monkeypatch, session, late, budget_ms, age)

    _finish(late)
    assert not delivery.orientation_delivered(SESSION)

    assert HEADING in _hook(session())
    assert delivery.orientation_delivered(SESSION)
    assert HEADING not in _hook(session())


@ROUTES
@BUDGETS
def test_the_next_hook_delivers_while_the_late_one_still_runs(
    monkeypatch, tmp_path, session, resident, route, budget_ms, age
) -> None:
    resident(route)
    late = tmp_path / "late"
    _time_out(monkeypatch, session, late, budget_ms, age)

    # Well inside the 15 seconds that A's claim used to last.
    assert HEADING in _hook(session())
    marker = delivery._delivered_marker(SESSION)
    attempt = delivery._attempt_marker(SESSION)
    confirmed = marker.read_bytes(), attempt.read_bytes()

    _finish(late)
    assert (marker.read_bytes(), attempt.read_bytes()) == confirmed
    assert HEADING not in _hook(session())


@ROUTES
@BUDGETS
def test_a_late_finish_leaves_a_newer_live_claim_alone(
    monkeypatch, tmp_path, session, resident, route, budget_ms, age
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    resident(route)
    late, newer = tmp_path / "late", tmp_path / "newer"
    _time_out(monkeypatch, session, late, budget_ms, age)

    with ThreadPoolExecutor(1) as pool:
        delivering = pool.submit(_hook, session(newer))
        try:
            _wait_for(Path(f"{newer}.started"))
            claimed = delivery._attempt_marker(SESSION).read_bytes()

            _finish(late)
            assert not delivery.orientation_delivered(SESSION)
            assert delivery._attempt_marker(SESSION).read_bytes() == claimed
            # B's claim still holds, so a parallel hook stays silent.
            assert HEADING not in _hook(session())
        finally:
            Path(f"{newer}.release").touch()
        assert HEADING in delivering.result(timeout=WAIT_SECONDS)
    assert delivery.orientation_delivered(SESSION)


@ROUTES
@pytest.mark.parametrize(
    "budget_ms,age",
    [
        (None, DEFAULT_BUDGET_SECONDS - CLIENT_WAIT_SECONDS),
        (str(int((CLIENT_WAIT_SECONDS + 1.0) * 1000)), 1.0),
    ],
    ids=["default", "shortened"],
)
@pytest.mark.parametrize("newer_confirms_first", [False, True])
def test_a_late_inprocess_fallback_is_not_delivered(
    monkeypatch,
    tmp_path,
    session,
    capsys,
    route,
    budget_ms,
    age,
    newer_confirms_first,
) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    process_age = [age]
    monkeypatch.setattr(
        "yoke_cli.hook_client_wall._process_age", lambda: process_age[0]
    )

    def unreachable(*_args, **_kwargs):
        raise client.ResidentUnavailable(
            "YOKE_HOOK_RESIDENT_UNREACHABLE",
            "test resident is down",
            log_path=tmp_path / "resident.log",
        )

    monkeypatch.setattr(client, "evaluate_with_resident", unreachable)
    monkeypatch.setattr(
        "yoke_cli.hook_client_wall.record_client_wall", lambda *_a: None
    )

    def run_hook() -> None:
        # Each hook is its own process: it inherits no claim, and starts from
        # the configured budget, not the one an outer fallback narrowed.
        with monkeypatch.context() as fresh:
            fresh.setattr(sys, "stdin", io.StringIO(session()))
            fresh.setenv(TOTAL_TIMEOUT_ENV, budget_ms or str(TOTAL_TIMEOUT_DEFAULT_MS))
            assert contextvars.Context().run(
                hooks.hook_evaluate, ["UserPromptSubmit"]
            ) == 0

    budget_left = (int(budget_ms or TOTAL_TIMEOUT_DEFAULT_MS) / 1000) - age
    ends = time.monotonic() + budget_left
    marker = delivery._delivered_marker(SESSION)
    confirmed_by_newer: list[bytes] = []
    evaluations: list[str] = []

    def outlive_the_first_hook(event: str, *, extra_context: str, **_kwargs) -> int:
        evaluations.append(extra_context)
        if len(evaluations) == 1:
            time.sleep(max(0.0, ends + 0.5 - time.monotonic()))
            process_age[0] = 0.0
            if newer_confirms_first:
                run_hook()
                confirmed_by_newer.append(marker.read_bytes())
        return _print_context(event, extra_context)

    _route(monkeypatch.setattr, route, outlive_the_first_hook)
    run_hook()

    if newer_confirms_first:
        assert marker.read_bytes() == confirmed_by_newer[0]
    else:
        assert not delivery.orientation_delivered(SESSION)
        run_hook()
    assert delivery.orientation_delivered(SESSION)
    assert [HEADING in context for context in evaluations] == [True, True]
    run_hook()
    assert HEADING not in evaluations[2]
    capsys.readouterr()
