"""Machine-local resident for canonical hook evaluation."""

from __future__ import annotations

import os
import signal
import socketserver
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from yoke_contracts.hook_budget import TOTAL_TIMEOUT_ENV, hook_budget_ms
from yoke_contracts.execution_provenance import collect_execution_provenance
from yoke_contracts.hook_evaluator_protocol import (
    HookEvaluatorProtocolError,
    HookEvaluatorRequest,
    RESIDENT_IDLE_TIMEOUT_SECONDS,
    send_frame,
)
from yoke_contracts.hook_process_context import (
    HookProcessContext,
    activate_process_context,
    install_process_context,
)
from yoke_harness.hook_observation_delivery import owned_diagnostic_line
from yoke_harness.hook_resident_probe import receive_request, same_revision
from yoke_contracts.hook_resident_transport import uses_named_pipe
from yoke_contracts.hook_resident_routing import (
    is_read_only_tool_event,
    message_probe_key,
)


_SERVER_POLL_SECONDS = 0.25
_DRAIN_SECONDS = 5.0
RESTART_FOR_INSTALLED_REVISION = "restart"
RETIRED_WHILE_IDLE = "idle"


if uses_named_pipe():
    from yoke_contracts.hook_resident_pipe_server import PipeServer as _TransportServer
else:

    class _TransportServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        pass


class _ResidentServer(_TransportServer):
    # Shutdown drains in-flight evaluations for a bounded time; any still
    # running then end with the process instead of holding it open.
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True
    # Hooks that connect while the evaluator loads wait here, not in a fallback.
    request_queue_size = 128

    def __init__(self, socket_path: str, lock_fd: int) -> None:
        install_process_context()
        self.socket_path = socket_path
        self.lock_fd = lock_fd
        self.loaded_revision = str(
            collect_execution_provenance().get("source_sha") or "unknown"
        )
        self.started_at = time.monotonic()
        self.last_activity = self.started_at
        self.active_requests = 0
        self.state_lock = threading.Lock()
        self.probe_lock = threading.Lock()
        self.last_message_probes: dict[str, float] = {}
        self.stop_event = threading.Event()
        self.restart_event = threading.Event()
        super().__init__(socket_path, _ResidentHandler)
        self.timeout = _SERVER_POLL_SECONDS

    def load_evaluator(self) -> None:
        """Import the canonical evaluator; queued hooks are answered after it."""
        from yoke_harness.hook_resident_http import ResidentHttpOpener
        from yoke_harness.hook_resident_observations import ObservationQueue

        self.http_opener = ResidentHttpOpener()
        self.observations = ObservationQueue(self.http_opener)
        from yoke_cli.commands.adapters.hook_inprocess import evaluate_inprocess
        from yoke_harness.hook_resident_warmup import preload_first_turn

        preload_first_turn()
        self.evaluate_inprocess = evaluate_inprocess

    def begin_request(self) -> None:
        with self.state_lock:
            self.active_requests += 1
            self.last_activity = time.monotonic()

    def end_request(self) -> None:
        with self.state_lock:
            self.active_requests = max(0, self.active_requests - 1)
            self.last_activity = time.monotonic()

    def idle_expired(self) -> bool:
        """Retire on idleness alone; shutdown drains under its own bound."""
        with self.state_lock:
            return self.active_requests == 0 and (
                time.monotonic() - self.last_activity >= RESIDENT_IDLE_TIMEOUT_SECONDS
            )

    def should_evaluate_locally(self, session_id: str) -> bool:
        if not session_id or not self.http_opener.observation_batch_supported():
            return False
        from yoke_harness.hook_resident_observations import (
            MESSAGE_PROBE_INTERVAL_SECONDS,
        )

        with self.probe_lock:
            last = self.last_message_probes.get(session_id)
        return last is not None and (
            time.monotonic() - last < MESSAGE_PROBE_INTERVAL_SECONDS
        )

    def mark_message_probe(self, session_id: str) -> None:
        if not session_id:
            return
        with self.probe_lock:
            self.last_message_probes[session_id] = time.monotonic()

    def evaluate(
        self, request: HookEvaluatorRequest
    ) -> tuple[dict[str, Any], tuple[str, str] | None]:
        if not os.path.isabs(request.cwd) or not os.path.isdir(request.cwd):
            return {
                "status": "error",
                "code": "YOKE_HOOK_RESIDENT_CONTEXT_INVALID",
                "detail": "caller cwd is unavailable; retry from an existing directory",
            }, None
        if request.deadline_monotonic is None:
            return {
                "status": "error",
                "code": "YOKE_HOOK_RESIDENT_PROTOCOL_ERROR",
                "detail": "request has no valid deadline_monotonic, so its CLI is "
                "older than this resident; run yoke update, then yoke hook "
                "resident restart from your own terminal",
            }, None
        started = time.monotonic()
        probe_key = message_probe_key(request.stdin)
        environment = dict(request.environment)
        drain_warning = ""
        if probe_key and request.event_name in {"Stop", "SessionEnd"}:
            # Publish queued tool completions before cleanup settles the launch.
            budget_ms = hook_budget_ms(environment)
            if not self.observations.drain(min(2.0, budget_ms / 2000), session_key=probe_key):
                drain_warning = owned_diagnostic_line(
                    "WARNING: YOKE_HOOK_SESSION_DRAIN_TIMEOUT: queued hooks may be refused "
                    "after session end",
                    failure_class="drain_timeout",
                    outcome="continue",
                    recovery="check the resident's telemetry delivery",
                )
            environment[TOTAL_TIMEOUT_ENV] = str(
                max(1, budget_ms - int((time.monotonic() - started) * 1000))
            )
        process = HookProcessContext(
            environment=environment,
            cwd=request.cwd,
            pid=request.pid,
            ppid=request.ppid,
        )
        read_only = is_read_only_tool_event(request.event_name, request.stdin)
        local = read_only and self.should_evaluate_locally(probe_key)
        self.http_opener.begin_hook_request()
        from yoke_cli.transport.http_request_context import use_http_opener

        context = activate_process_context(process)
        with context as capture, use_http_opener(self.http_opener):
            from yoke_cli.commands.adapters.hook_config_dedup import (
                is_cursor_config_invocation,
            )

            deferred = None
            opener = self.http_opener
            if local:
                from yoke_harness.hook_observation_capture import (
                    DeferredObservationOpener,
                )

                deferred = DeferredObservationOpener(
                    client_wall_supported=self.http_opener.client_wall_supported()
                )
                opener = deferred
            exit_code = self.evaluate_inprocess(
                request.event_name,
                request.stdin,
                dry_run=request.dry_run,
                cursor_invocation=is_cursor_config_invocation(
                    request.environment, request.stdin
                ),
                http_opener=opener,
                evaluator="resident",
                warm_duration_ms=int((time.monotonic() - self.started_at) * 1000),
                client_timing_id=request.client_timing_id,
                client_started_monotonic=request.client_started_monotonic,
                deadline_monotonic=request.deadline_monotonic,
            )
            hook_wait_ms = int((time.monotonic() - started) * 1000)
            if deferred is not None:
                self.observations.enqueue(
                    deferred.observation(hook_wait_ms=hook_wait_ms, session_key=probe_key)
                )
            elif read_only and self.http_opener.message_probe_ran():
                self.mark_message_probe(probe_key)
            stdout = capture.stdout
            stderr = capture.stderr + drain_warning + self.observations.diagnostic()
        target = (
            deferred.client_wall_target()
            if deferred is not None
            else self.http_opener.client_wall_target()
        )
        return {
            "status": "ok",
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": int(exit_code),
        }, target


class _ResidentHandler(socketserver.BaseRequestHandler):
    server: _ResidentServer

    def handle(self) -> None:
        from yoke_harness.hooks.denial_relay import (
            hold_denial_audits,
            send_held_denial_audits,
        )

        self.server.begin_request()
        # A deny's audit POST waits for the reply; the caller's budget cannot.
        held_audits = hold_denial_audits()
        request = None
        client_wall_target = None
        try:
            self.request.settimeout(15.0)
            try:
                request = receive_request(self.request, self.server.loaded_revision)
                if request is None:
                    return
                if not same_revision(request.revision, self.server.loaded_revision):
                    send_frame(
                        self.request,
                        {
                            "status": "restart",
                            "loaded_revision": self.server.loaded_revision,
                            "requested_revision": request.revision,
                        },
                    )
                    self.server.restart_event.set()
                    return
                response, client_wall_target = self.server.evaluate(request)
            except HookEvaluatorProtocolError as exc:
                response = {
                    "status": "error",
                    "code": "YOKE_HOOK_RESIDENT_PROTOCOL_ERROR",
                    "detail": str(exc),
                }
            except Exception as exc:  # client falls back to canonical in-process
                traceback.print_exc()
                response = {
                    "status": "error",
                    "code": "YOKE_HOOK_RESIDENT_CRASHED",
                    "detail": f"resident evaluation crashed ({type(exc).__name__})",
                }
            from yoke_harness.hook_resident_client_wall import reply_with_client_wall

            reply_with_client_wall(
                self.request,
                response,
                request,
                self.server.observations if client_wall_target is not None else None,
                client_wall_target,
            )
        finally:
            send_held_denial_audits(held_audits)
            self.server.end_request()


def _exit_reason(server: _ResidentServer) -> str | None:
    """Why this accept loop should stop, or ``None`` to keep serving.

    Nothing here consults the telemetry queue: waiting for a flush before
    leaving blocked the upgrade behind an undeliverable batch, and the
    drain that wait interleaved with admission held every caller on the
    machine to two hooks per second.
    """
    if server.restart_event.is_set():
        return RESTART_FOR_INSTALLED_REVISION
    if server.idle_expired():
        return RETIRED_WHILE_IDLE
    return None


def _unlink_socket(path: Path) -> None:
    if not uses_named_pipe():
        path.unlink(missing_ok=True)


def _serve(socket_path: Path, lock_fd: int) -> bool:
    _unlink_socket(socket_path)
    server = _ResidentServer(str(socket_path), lock_fd)
    if not uses_named_pipe():
        socket_path.chmod(0o600)

    restart = False
    try:
        # Until the evaluator loads, SIGTERM keeps its default and ends the
        # process at once: nothing is in flight, and queued callers retry.
        server.load_evaluator()
        signal.signal(signal.SIGTERM, lambda *_: server.stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: server.stop_event.set())
        while not server.stop_event.is_set():
            reason = _exit_reason(server)
            if reason is not None:
                restart = reason == RESTART_FOR_INSTALLED_REVISION
                break
            server.handle_request()
    finally:
        server.server_close()
        drained_by = time.monotonic() + _DRAIN_SECONDS
        while server.active_requests and time.monotonic() < drained_by:
            time.sleep(0.05)
        if hasattr(server, "observations"):  # the evaluator finished loading
            if not server.observations.close(drain_timeout=2.0):
                from yoke_harness import hook_observation_delivery as delivery

                sys.stderr.write(delivery.drain_timeout_warning())
            server.http_opener.close()
        _unlink_socket(socket_path)
    return restart


if __name__ == "__main__":
    from yoke_harness.hook_resident_entry import main

    raise SystemExit(main(_serve))
