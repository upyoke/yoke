"""Machine-local control-plane poll outcome for ``yoke relay status``.

Persisted beside report-delivery health, but omitted from
``sanitize_relay_health`` so heartbeats keep the existing fleet contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re

from yoke_contracts.https_retry_policy import (
    error_code_is_terminal_authentication,
)
from yoke_harness.session_relay_health import (
    _LOCK,
    _health_path,
    _load,
    _utc_now,
    _write,
)

_DIAGNOSED_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}$")

_CREDENTIAL_CODES = frozenset(
    {"machine_credential_required", "machine_credential_mismatch"}
)
_RECONNECT_DESTINATION = (
    "Control-plane connection failed ({code}). Run `yoke connect` again with "
    "this relay's server and saved connection name to bind the machine credential, "
    "then check `yoke relay status` on that connection. "
    "`yoke relay install` alone does not mint credentials."
)
_CONNECT_THEN_INSTALL = (
    "Control-plane connection failed ({code}). Reconnect this machine with "
    "`yoke connect`, then `yoke relay install` so the loaded service uses the "
    "new credential. `yoke relay install` alone does not mint credentials."
)
_MACHINE_UNREGISTERED = "machine_unregistered"
_REGISTER_MACHINE = (
    "Control-plane poll refused ({code}): this machine is not registered in "
    "the universe the relay polls. Register it there: for a local universe "
    "rerun `yoke init --local`; for a server connection run "
    "`yoke machine register`. The relay's next poll then succeeds; check "
    "`yoke relay status`."
)
_RESTORE_TRANSPORT = (
    "Control-plane connection failed ({code}). Restore control-plane transport "
    "and leave the relay running; `yoke relay install` alone does not mint "
    "credentials."
)


def diagnosed_poll_code(reason: object) -> str:
    """Return a bounded identifier, never a truncated exception or URL."""
    if isinstance(reason, BaseException):
        name = type(reason).__name__
        return name if _DIAGNOSED_CODE.fullmatch(name) else "poll_failed"
    text = " ".join(str(reason or "").split())
    if not text:
        return "poll_failed"
    token = text.split(":", 1)[0].strip()
    if "://" in text or "@" in text:
        if token[:1].isupper() and _DIAGNOSED_CODE.fullmatch(token):
            return token
        return "poll_failed"
    return token if _DIAGNOSED_CODE.fullmatch(token) else "poll_failed"


def _bounded_poll(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        return {}
    status = str(value.get("status") or "").strip()
    if status not in {"ok", "failed", "pending"}:
        return {}
    result: dict[str, object] = {"status": status}
    try:
        consecutive = max(
            0, min(int(value.get("consecutive_failures") or 0), 1_000_000)
        )
    except (TypeError, ValueError):
        consecutive = 0
    if consecutive:
        result["consecutive_failures"] = consecutive
    if value.get("error_code"):
        result["error_code"] = diagnosed_poll_code(value.get("error_code"))
    for key in ("first_failed_at", "last_failed_at", "last_succeeded_at"):
        stamp = str(value.get(key) or "").strip()[:32]
        if stamp:
            result[key] = stamp
    return result


def _replace_poll(
    state_dir: Path | None,
    update: Mapping[str, object],
    *,
    drop: tuple[str, ...] = (),
) -> None:
    with _LOCK:
        path = _health_path(state_dir)
        document = _load(path)
        previous = document.get("poll_outcome")
        poll = dict(previous) if isinstance(previous, Mapping) else {}
        poll.update(dict(update))
        for key in drop:
            poll.pop(key, None)
        document["poll_outcome"] = poll
        _write(path, document)


def record_poll_failure(
    state_dir: Path | None,
    *,
    error_code: str,
    now: str | None = None,
) -> None:
    """Record the current control-plane poll refusal for local status."""
    observed = now or _utc_now()
    with _LOCK:
        path = _health_path(state_dir)
        document = _load(path)
        previous = document.get("poll_outcome")
        poll = dict(previous) if isinstance(previous, Mapping) else {}
        continuing = str(poll.get("status") or "") == "failed"
        try:
            count = int(poll.get("consecutive_failures") or 0) if continuing else 0
        except (TypeError, ValueError):
            count = 0
        poll.update(
            {
                "status": "failed",
                "error_code": diagnosed_poll_code(error_code),
                "consecutive_failures": count + 1,
                "first_failed_at": (poll.get("first_failed_at") if continuing else None)
                or observed,
                "last_failed_at": observed,
            }
        )
        document["poll_outcome"] = poll
        _write(path, document)


def record_poll_success(state_dir: Path | None, *, now: str | None = None) -> None:
    """Clear the current poll failure after a successful handshake."""
    _replace_poll(
        state_dir,
        {
            "status": "ok",
            "consecutive_failures": 0,
            "last_succeeded_at": now or _utc_now(),
        },
        drop=("error_code", "first_failed_at"),
    )


def reset_poll_outcome(state_dir: Path | None) -> None:
    """Drop inherited current success so a new daemon does not look connected."""
    _replace_poll(
        state_dir,
        {"status": "pending", "consecutive_failures": 0},
        drop=("error_code", "first_failed_at"),
    )


def attach_poll_outcome(
    health: dict[str, object], document: Mapping[str, object]
) -> dict[str, object]:
    """Copy the local poll outcome onto sanitized report-delivery health."""
    poll = _bounded_poll(document.get("poll_outcome"))
    if poll:
        health["poll_outcome"] = poll
    return health


def connection_recovery(code: str) -> str:
    """Operator recovery for one failed control-plane poll code."""
    if code in _CREDENTIAL_CODES:
        return _RECONNECT_DESTINATION.format(code=code)
    if code == _MACHINE_UNREGISTERED:
        return _REGISTER_MACHINE.format(code=code)
    if error_code_is_terminal_authentication(code):
        return _CONNECT_THEN_INSTALL.format(code=code)
    return _RESTORE_TRANSPORT.format(code=code)


def poll_connection_recovery(health: Mapping[str, object]) -> str:
    """Operator recovery for a failed or not-yet-proven control-plane poll."""
    poll = health.get("poll_outcome")
    poll = poll if isinstance(poll, Mapping) else {}
    status = str(poll.get("status") or "")
    if status == "failed":
        return connection_recovery(str(poll.get("error_code") or "poll_failed"))
    if status == "pending":
        return (
            "Relay is loaded but has not completed a control-plane poll yet. "
            "Wait for the next cycle; a previous success is not the current verdict."
        )
    return ""


__all__ = [
    "attach_poll_outcome",
    "connection_recovery",
    "diagnosed_poll_code",
    "poll_connection_recovery",
    "record_poll_failure",
    "record_poll_success",
    "reset_poll_outcome",
]
