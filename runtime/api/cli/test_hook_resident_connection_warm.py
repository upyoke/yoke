"""The resident keeps its server connection warm only while hooks are recent."""

from __future__ import annotations

import time
import urllib.request

import httpx

from yoke_harness import hook_resident_http
from yoke_harness.hook_resident_http import ResidentHttpOpener


def _opener(seen: list[str]) -> ResidentHttpOpener:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={"ok": True})

    opener = ResidentHttpOpener()
    opener._client.close()
    opener._client = httpx.Client(transport=httpx.MockTransport(answer))
    return opener


def _evaluate(opener: ResidentHttpOpener) -> None:
    request = urllib.request.Request(
        "https://control-plane.test/v1/hooks/evaluate",
        data=b"{}",
        headers={"Authorization": "Bearer test"},
    )
    opener.begin_hook_request()
    opener(request, timeout=5).close()


def _wait_for(condition, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


def test_no_health_read_runs_before_any_hook(monkeypatch) -> None:
    monkeypatch.setattr(hook_resident_http, "CONNECTION_WARM_INTERVAL_S", 0.02)
    seen: list[str] = []
    opener = _opener(seen)
    try:
        time.sleep(0.2)
        assert seen == []
        assert opener._warm_thread is None
    finally:
        opener.close()


def test_recent_hooks_keep_the_connection_warm_until_they_stop(monkeypatch) -> None:
    monkeypatch.setattr(hook_resident_http, "CONNECTION_WARM_INTERVAL_S", 0.02)
    monkeypatch.setattr(hook_resident_http, "CONNECTION_WARM_ACTIVE_S", 0.3)
    seen: list[str] = []
    opener = _opener(seen)
    try:
        _evaluate(opener)
        assert seen == ["/v1/hooks/evaluate"]
        assert _wait_for(lambda: seen.count("/v1/health") >= 2)
        time.sleep(0.35)  # The active window has passed: reads stop.
        settled = len(seen)
        time.sleep(0.2)
        assert len(seen) == settled
    finally:
        opener.close()


def test_close_stops_the_connection_warm_thread(monkeypatch) -> None:
    monkeypatch.setattr(hook_resident_http, "CONNECTION_WARM_INTERVAL_S", 0.02)
    seen: list[str] = []
    opener = _opener(seen)
    _evaluate(opener)
    thread = opener._warm_thread
    assert thread is not None
    opener.close()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_a_failed_health_read_leaves_hooks_untouched(monkeypatch) -> None:
    monkeypatch.setattr(hook_resident_http, "CONNECTION_WARM_INTERVAL_S", 0.02)
    calls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v1/health":
            raise httpx.ConnectError("edge closed")
        return httpx.Response(200, json={"ok": True})

    opener = ResidentHttpOpener()
    opener._client.close()
    opener._client = httpx.Client(transport=httpx.MockTransport(answer))
    try:
        _evaluate(opener)
        assert _wait_for(lambda: calls.count("/v1/health") >= 2)
        _evaluate(opener)
        assert calls.count("/v1/hooks/evaluate") == 2
        assert opener._warm_thread is not None and opener._warm_thread.is_alive()
    finally:
        opener.close()
