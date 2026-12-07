"""The resident keeps its server connection warm only while hooks are recent."""

from __future__ import annotations

import urllib.request

import httpx

from yoke_harness.hook_resident_http import (
    CONNECTION_WARM_ACTIVE_S,
    CONNECTION_WARM_INTERVAL_S,
    ResidentHttpOpener,
)


class _Clock:
    def __init__(self) -> None:
        self.now = 10_000.0

    def __call__(self) -> float:
        return self.now


def _opener(answer) -> tuple[ResidentHttpOpener, _Clock]:
    opener = ResidentHttpOpener()
    opener._client.close()
    opener._client = httpx.Client(transport=httpx.MockTransport(answer))
    clock = _Clock()
    opener._clock = clock
    return opener, clock


def _recording(seen: list[str]):
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    return answer


def _evaluate(opener: ResidentHttpOpener) -> None:
    request = urllib.request.Request(
        "https://control-plane.test/v1/hooks/evaluate",
        data=b"{}",
        headers={"Authorization": "Bearer test"},
    )
    opener.begin_hook_request()
    opener(request, timeout=5).close()


def test_no_health_read_runs_before_any_hook() -> None:
    seen: list[str] = []
    opener, clock = _opener(_recording(seen))
    try:
        clock.now += CONNECTION_WARM_INTERVAL_S * 3
        assert opener._warm_tick() is False
        assert seen == []
        assert opener._warm_thread is None
    finally:
        opener.close()


def test_recent_hooks_keep_the_connection_warm_until_they_stop() -> None:
    seen: list[str] = []
    opener, clock = _opener(_recording(seen))
    try:
        _evaluate(opener)
        clock.now += CONNECTION_WARM_INTERVAL_S / 2
        assert opener._warm_tick() is False  # The pool was used just now.

        clock.now += CONNECTION_WARM_INTERVAL_S
        assert opener._warm_tick() is True
        assert opener._warm_tick() is False  # The read itself counts as use.

        clock.now += CONNECTION_WARM_INTERVAL_S
        assert opener._warm_tick() is True
        assert seen == ["/v1/hooks/evaluate", "/v1/health", "/v1/health"]

        clock.now += CONNECTION_WARM_ACTIVE_S  # Hooks have stopped.
        assert opener._warm_tick() is False
        assert seen.count("/v1/health") == 2
    finally:
        opener.close()


def test_a_hook_in_between_resets_the_idle_interval() -> None:
    seen: list[str] = []
    opener, clock = _opener(_recording(seen))
    try:
        _evaluate(opener)
        clock.now += CONNECTION_WARM_INTERVAL_S - 1
        _evaluate(opener)
        clock.now += CONNECTION_WARM_INTERVAL_S - 1
        assert opener._warm_tick() is False
        assert "/v1/health" not in seen
    finally:
        opener.close()


def test_close_stops_the_connection_warm_thread() -> None:
    opener, _clock = _opener(_recording([]))
    _evaluate(opener)
    thread = opener._warm_thread
    assert thread is not None and thread.is_alive()
    opener.close()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_failed_health_read_leaves_hooks_untouched() -> None:
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v1/health":
            raise httpx.ConnectError("edge closed")
        return httpx.Response(200, json={"ok": True})

    opener, clock = _opener(answer)
    try:
        _evaluate(opener)
        clock.now += CONNECTION_WARM_INTERVAL_S
        assert opener._warm_tick() is True
        _evaluate(opener)
        assert calls == ["/v1/hooks/evaluate", "/v1/health", "/v1/hooks/evaluate"]
    finally:
        opener.close()


def test_any_failure_in_a_health_read_is_absorbed() -> None:
    """A non-HTTP error, or a client closed mid-tick, never ends the thread."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/health":
            raise ValueError("not a JSON answer")
        return httpx.Response(200, json={"ok": True})

    opener, clock = _opener(answer)
    try:
        _evaluate(opener)
        clock.now += CONNECTION_WARM_INTERVAL_S
        assert opener._warm_tick() is True
        opener._client.close()
        clock.now += CONNECTION_WARM_INTERVAL_S
        assert opener._warm_tick() is True
    finally:
        opener.close()
