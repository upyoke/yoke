"""Persistent HTTPS opener owned by the resident hook evaluator."""

from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import httpx

from yoke_contracts.api_urls import HEALTH_PATH
from yoke_contracts.response_limits import SMALL_JSON_RESPONSE_LIMIT_BYTES
from yoke_contracts.hook_evaluator_protocol import (
    HOOK_CLIENT_WALL_CAPABILITY,
    HOOK_CLIENT_WALL_PATH,
    HOOK_OBSERVATION_BATCH_CAPABILITY,
)


# The hosted edge closes a keep-alive connection after between 65 and 90 s
# idle, and the next hook then pays a fresh TLS handshake (about 100 ms).
# While hooks are recent, an unauthenticated health read on the same pool
# keeps one connection open. It runs beside hooks, never on their path, and
# a failed read only means the next hook reconnects as it would anyway.
# This owns only the server connection. The relay's ResidentKeepWarm
# (yoke_cli.hook_resident_keepwarm) owns the resident process's lifetime; this
# read is not hook activity and never delays the resident's idle retirement.
CONNECTION_WARM_INTERVAL_S = 40.0
CONNECTION_WARM_ACTIVE_S = 600.0
_CONNECTION_WARM_TIMEOUT_S = 5.0

_HOP_BY_HOP_HEADERS = frozenset(
    {"connection", "content-length", "host", "proxy-connection", "transfer-encoding"}
)


class _ResidentHttpResponse:
    """The urllib-shaped response consumed by ``request_json``."""

    def __init__(
        self,
        *,
        body: bytes,
        status: int,
        headers: dict[str, str],
        url: str,
    ) -> None:
        self._body = io.BytesIO(body)
        self.status = status
        self.headers = headers
        self._url = url

    def read(self, size: int = -1) -> bytes:
        return self._body.read(size)

    def getcode(self) -> int:
        return self.status

    def geturl(self) -> str:
        return self._url

    def close(self) -> None:
        self._body.close()

    def __enter__(self) -> "_ResidentHttpResponse":
        return self

    def __exit__(self, *_args) -> bool:
        self.close()
        return False


class ResidentHttpOpener:
    """Thread-safe opener backed by one keep-alive connection pool."""

    def __init__(self) -> None:
        self._observation_batch_supported = threading.Event()
        self._client_wall_supported = threading.Event()
        self._request_state = threading.local()
        self._warm_lock = threading.Lock()
        self._warm_url = ""
        self._last_hook = 0.0
        self._last_request = 0.0
        self._closed = threading.Event()
        self._warm_thread: threading.Thread | None = None
        self._clock = time.monotonic
        self._client = httpx.Client(
            follow_redirects=False,
            limits=httpx.Limits(
                max_connections=64,
                max_keepalive_connections=16,
                keepalive_expiry=600.0,
            ),
        )

    def __call__(
        self,
        request: urllib.request.Request,
        timeout: float | None = None,
    ) -> _ResidentHttpResponse:
        headers = {
            key: value
            for key, value in request.header_items()
            if key.casefold() not in _HOP_BY_HOP_HEADERS
        }
        evaluates_hook = request.full_url.endswith("/v1/hooks/evaluate")
        if evaluates_hook:
            authorization = next(
                (
                    value
                    for key, value in headers.items()
                    if key.casefold() == "authorization"
                ),
                "",
            )
            base_url = request.full_url[: -len("/v1/hooks/evaluate")]
            self._request_state.client_wall_target = (
                base_url + HOOK_CLIENT_WALL_PATH,
                authorization,
            )
            self._note_hook(base_url + HEALTH_PATH)
        with self._warm_lock:
            self._last_request = self._clock()
        body: Any = request.data
        if isinstance(body, str):
            body = body.encode("utf-8")
        try:
            with self._client.stream(
                request.get_method(),
                request.full_url,
                headers=headers,
                content=body,
                timeout=timeout,
            ) as response:
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > SMALL_JSON_RESPONSE_LIMIT_BYTES:
                        raise urllib.error.URLError(
                            "resident hook response exceeded its size limit"
                        )
                    chunks.append(chunk)
                response_body = b"".join(chunks)
                if response.status_code == 200:
                    payload = self._record_capabilities(response_body)
                    if evaluates_hook and payload.get("message_probe") is True:
                        self._request_state.message_probe = True
                return _ResidentHttpResponse(
                    body=response_body,
                    status=response.status_code,
                    headers=dict(response.headers),
                    url=str(response.url),
                )
        except urllib.error.URLError:
            raise
        except httpx.TimeoutException as exc:
            raise TimeoutError(
                f"resident keep-alive request timed out ({type(exc).__name__})"
            ) from None
        except (httpx.HTTPError, OSError) as exc:
            raise urllib.error.URLError(
                f"resident keep-alive request failed ({type(exc).__name__})"
            ) from None

    def _record_capabilities(self, response_body: bytes) -> dict[str, Any]:
        try:
            payload = json.loads(response_body)
        except (TypeError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        capabilities = payload.get("capabilities")
        if (
            isinstance(capabilities, list)
            and HOOK_OBSERVATION_BATCH_CAPABILITY in capabilities
        ):
            self._observation_batch_supported.set()
        if (
            isinstance(capabilities, list)
            and HOOK_CLIENT_WALL_CAPABILITY in capabilities
        ):
            self._client_wall_supported.set()
        return payload

    def observation_batch_supported(self) -> bool:
        """Whether the active control plane advertised the batch endpoint."""
        return self._observation_batch_supported.is_set()

    def begin_hook_request(self) -> None:
        self._request_state.client_wall_target = None
        self._request_state.message_probe = False

    def message_probe_ran(self) -> bool:
        """Whether this thread's hook evaluation leased its session inbox.

        A server that predates the ``message_probe`` response field never
        sets it, so its round trips never suppress a later lease.
        """
        return bool(getattr(self._request_state, "message_probe", False))

    def client_wall_supported(self) -> bool:
        return self._client_wall_supported.is_set()

    def client_wall_target(self) -> tuple[str, str] | None:
        if not self._client_wall_supported.is_set():
            return None
        target = getattr(self._request_state, "client_wall_target", None)
        return target if target and target[1] else None

    def _note_hook(self, health_url: str) -> None:
        with self._warm_lock:
            self._warm_url = health_url
            self._last_hook = self._clock()
            if self._warm_thread is None and not self._closed.is_set():
                self._warm_thread = threading.Thread(
                    target=self._keep_connection_warm,
                    name="hook-connection-warm",
                    daemon=True,
                )
                self._warm_thread.start()

    def _keep_connection_warm(self) -> None:
        while not self._closed.wait(CONNECTION_WARM_INTERVAL_S):
            self._warm_tick()

    def _warm_tick(self) -> bool:
        """Send one health read if a hook is recent and the pool sat idle."""
        with self._warm_lock:
            now = self._clock()
            url = self._warm_url
            due = bool(url) and (
                now - self._last_hook < CONNECTION_WARM_ACTIVE_S
                and now - self._last_request >= CONNECTION_WARM_INTERVAL_S
            )
            if due:
                self._last_request = now
        if due:
            try:
                self._client.get(url, timeout=_CONNECTION_WARM_TIMEOUT_S).close()
            except Exception:  # noqa: BLE001 - never ends the thread or reaches a hook
                # Any failure, including a client closed mid-tick, only means
                # the next hook reconnects, exactly as without this read.
                pass
        return due

    def close(self) -> None:
        self._closed.set()
        self._client.close()


__all__ = [
    "CONNECTION_WARM_ACTIVE_S",
    "CONNECTION_WARM_INTERVAL_S",
    "ResidentHttpOpener",
]
