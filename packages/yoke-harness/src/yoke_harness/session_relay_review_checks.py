"""Read the review requests this machine's person opened with ``gh`` or ``glab``.

Each relay poll asks the control plane which of those requests are due
(about once a minute while an item waits in review), reads each with the
developer's own ``gh`` or ``glab`` in the project's checkout, and reports
what the host said. The control plane compares it with the last read and
tells the item's holder what changed. Nothing here stores or sends a token.

A machine that just logged in can run its relay before its network is up,
and ``gh`` then fails as if signed out. So a failed read first checks
whether the provider's host is reachable; while it is not, the read waits
and retries, for at most :data:`REVIEW_NETWORK_WAIT_SECONDS`, and a network
that never comes up is reported as that cause rather than as a sign-in
failure.

A crash while reading one request is reported as that read's failure, so
the item's holder is told the cause the same way as for any failed read.
"""

from __future__ import annotations

import logging
import socket
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from yoke_contracts.api.function_call import TargetRef
from yoke_contracts.review_request import ReviewHostError, ReviewRequest, request_snapshot
from yoke_contracts.session_control.function_ids import (
    RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
    RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
)
from yoke_contracts.session_control.review_watch import (
    CHECKOUT_MISSING,
    NETWORK_UNREACHABLE,
    READER_CRASHED,
    REVIEW_NETWORK_WAIT_SECONDS,
    ReviewCheck,
)

_LOGGER = logging.getLogger(__name__)
#: Pauses between reachability probes while the network comes up.
NETWORK_PAUSES = (2.0, 3.0, 5.0, 10.0, 15.0, 15.0, 15.0, 15.0, 20.0, 20.0)
#: Reads retried once the host is reachable again (``gh`` may lag the network).
READS_AFTER_NETWORK = 3
_CALL_TIMEOUT_SECONDS = 30
_PROBE_TIMEOUT_SECONDS = 5.0

ReadRequest = Callable[[str, str, str], ReviewRequest]


def _checkouts() -> dict[int, Path]:
    from yoke_contracts.machine_config import reader as machine_config

    return {
        project.project_id: project.checkout
        for project in machine_config.configured_projects(existing_only=True)
    }


def _read(repo_root: str, provider: str, number: str) -> ReviewRequest:
    from yoke_contracts.runtime_ports.credentialed_git import get_credentialed_git

    return get_credentialed_git().review_host(repo_root, provider).read(number)


def _provider_host(repo_root: str) -> str:
    from yoke_cli.config.credentialed_git_command import remote_url
    from yoke_cli.config.repository_sign_in import host_of

    return host_of(remote_url(repo_root, "origin", push=True) or "")


def host_reachable(host: str) -> bool:
    """Whether a TCP connection to ``host``'s HTTPS port opens now."""
    if not host:
        return True
    try:
        with socket.create_connection((host, 443), timeout=_PROBE_TIMEOUT_SECONDS):
            return True
    except OSError:
        return False


class _Network:
    """Waits for each provider host once per poll and remembers the answer."""

    def __init__(self, reachable: Callable[[str], bool], sleep: Callable[[float], None],
                 clock: Callable[[], float]) -> None:
        self.reachable, self.sleep, self.clock = reachable, sleep, clock
        self.down: dict[str, str] = {}

    def wait(self, host: str) -> str:
        """``""`` once ``host`` is reachable; the cause if it never became so."""
        if host in self.down:
            return self.down[host]
        started = self.clock()
        for pause in NETWORK_PAUSES:
            if self.reachable(host):
                return ""
            if self.clock() - started + pause > REVIEW_NETWORK_WAIT_SECONDS:
                break
            self.sleep(pause)
        if self.reachable(host):
            return ""
        waited = int(self.clock() - started)
        cause = (
            f"{host}:443 was not reachable from this machine for {waited}s (the "
            "network may not be up yet after login, or is down); the relay reads "
            "again on its next poll"
        )
        self.down[host] = cause
        return cause


def _result(check: ReviewCheck) -> dict[str, Any]:
    return {"public_ref": check.public_ref, "lease_id": check.lease_id}


def read_check(
    check: ReviewCheck,
    checkouts: Mapping[int, Path],
    network: _Network,
    *,
    read: ReadRequest = _read,
    provider_host: Callable[[str], str] = _provider_host,
) -> dict[str, Any]:
    """One leased check's result: the request as the host says, or why not."""
    result = _result(check)
    checkout = checkouts.get(check.project_id)
    if checkout is None:
        result["error_code"] = CHECKOUT_MISSING
        result["error"] = (
            f"this machine has no checkout of {check.public_ref}'s project; "
            "add one with `yoke project install` so its relay can read the request"
        )
        return result
    repo_root, provider, number = str(checkout), check.provider, check.number
    attempts = 0
    while True:
        attempts += 1
        try:
            result["request"] = request_snapshot(read(repo_root, provider, number))
            return result
        except ReviewHostError as exc:
            failure = exc
        host = provider_host(repo_root)
        if network.reachable(host) or attempts >= READS_AFTER_NETWORK:
            result["error_code"] = failure.reason
            result["error"] = str(failure)[:2000]
            return result
        cause = network.wait(host)
        if cause:
            result["error_code"] = NETWORK_UNREACHABLE
            result["error"] = f"{cause}. Last {provider} answer: {failure}"[:2000]
            return result


def _read_all(
    checks: list[ReviewCheck],
    network: _Network,
    *,
    read: ReadRequest,
    checkouts: Callable[[], Mapping[int, Path]],
    provider_host: Callable[[str], str],
) -> list[dict[str, Any]]:
    """Every check's result; one that crashes reports how and spares the rest."""
    local: Mapping[int, Path] | None = None
    results: list[dict[str, Any]] = []
    for check in checks:
        try:
            if local is None:
                local = checkouts()
            results.append(
                read_check(check, local, network, read=read, provider_host=provider_host)
            )
        except Exception as exc:  # noqa: BLE001 - reported to the item's holder
            cause = f"{type(exc).__name__}: {exc}"[:250]  # the advice below must fit too
            results.append({
                **_result(check),
                "error_code": READER_CRASHED,
                "error": (
                    f"this machine's relay crashed reading it ({cause}); update Yoke "
                    "there, and report it with `yoke feedback --to yoke` if it repeats"
                ),
            })
    return results


def check_review_requests(
    dispatcher: Callable[..., Any],
    inventory: Any,
    *,
    read: ReadRequest = _read,
    reachable: Callable[[str], bool] = host_reachable,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    checkouts: Callable[[], Mapping[int, Path]] = _checkouts,
    provider_host: Callable[[str], str] = _provider_host,
) -> dict[str, Any]:
    """Claim the due review checks, read each, and report them in one call."""
    base = {
        "relay_id": inventory.relay_id,
        "machine_id": inventory.machine_id,
        "projects": list(inventory.project_ids),
    }
    response = dispatcher(
        function_id=RELAY_REVIEW_CHECKS_CLAIM_FUNCTION_ID,
        target=TargetRef(kind="global"),
        payload=base,
        timeout_s=_CALL_TIMEOUT_SECONDS,
    )
    if not getattr(response, "success", False):
        error = getattr(response, "error", None)
        code = getattr(error, "code", "review_checks_claim_failed")
        _LOGGER.warning("relay review checks refused (%s): %s", code,
                        getattr(error, "message", ""))
        return {"state": "claim_failed", "error_code": code}
    claimed = (getattr(response, "result", None) or {}).get("checks") or ()
    checks = [ReviewCheck.model_validate(check) for check in claimed]
    if not checks:
        return {"state": "none", "checked": 0}
    results = _read_all(
        checks, _Network(reachable, sleep, clock),
        read=read, checkouts=checkouts, provider_host=provider_host,
    )
    report = dispatcher(
        function_id=RELAY_REVIEW_CHECKS_REPORT_FUNCTION_ID,
        target=TargetRef(kind="global"),
        payload={**base, "results": results},
        timeout_s=_CALL_TIMEOUT_SECONDS,
    )
    if not getattr(report, "success", False):
        error = getattr(report, "error", None)
        code = getattr(error, "code", "review_checks_report_failed")
        _LOGGER.warning("relay review report refused (%s): %s", code,
                        getattr(error, "message", ""))
        return {"state": "report_failed", "error_code": code, "checked": len(results)}
    failed = [r for r in results if r.get("error_code")]
    for entry in failed:
        _LOGGER.warning("review read failed for %s (%s): %s", entry["public_ref"],
                        entry["error_code"], entry.get("error", ""))
    refused = (getattr(report, "result", None) or {}).get("refused") or ()
    for entry in refused:
        _LOGGER.warning("relay review report refused for %s: %s",
                        entry.get("public_ref"), entry.get("reason"))
    return {"state": "reported", "checked": len(results), "failed": len(failed)}


def run_review_checks(dispatcher: Callable[..., Any], inventory: Any) -> dict[str, Any]:
    """:func:`check_review_requests` for the relay poll: a failure spares the poll."""
    try:
        return check_review_requests(dispatcher, inventory)
    except Exception as exc:  # noqa: BLE001 - the next poll reads them again
        cause = f"{type(exc).__name__}: {exc}"
        _LOGGER.warning("relay review checks failed: %s", cause)
        return {"state": "failed", "error": cause}


__all__ = [
    "NETWORK_PAUSES",
    "READS_AFTER_NETWORK",
    "check_review_requests",
    "host_reachable",
    "read_check",
    "run_review_checks",
]
