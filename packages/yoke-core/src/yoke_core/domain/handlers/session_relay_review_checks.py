"""Registered handlers for a machine relay's review checks.

``claim`` leases the ``gh``/``glab`` requests the relay's person opened that
are due for a read in the projects the relay serves; ``report`` stores what
each host said, queues what changed, and delivers it to each item's holder
(:mod:`yoke_core.domain.review_watch`).
"""

from __future__ import annotations

from typing import Any

from yoke_contracts.api.function_call import FunctionCallRequest, HandlerOutcome
from yoke_contracts.review_request import request_from_snapshot
from yoke_contracts.session_control.review_watch import (
    ReviewChecksClaimRequest,
    ReviewChecksReportRequest,
)
from yoke_contracts.timestamps import utc_now
from yoke_core.domain.handlers.session_relay import (
    _actor_id,
    _failure,
    _require_active_machine,
    _target_failure,
)
from yoke_core.domain.session_relay_types import SessionRelayError


def _authorize(conn: Any, request: FunctionCallRequest, payload: Any) -> int:
    from yoke_core.domain.session_relay_authorization import (
        require_relay_project_authority,
    )

    actor_id = _actor_id(request)
    _require_active_machine(conn, machine_id=payload.machine_id, actor_id=actor_id)
    require_relay_project_authority(conn, actor_id=actor_id, project_ids=payload.projects)
    return actor_id


def handle_review_checks_claim(request: FunctionCallRequest) -> HandlerOutcome:
    """Lease the review requests this relay should read now."""
    if invalid := _target_failure(request):
        return invalid
    try:
        payload = ReviewChecksClaimRequest.model_validate(request.payload or {})
    except Exception as exc:
        return _failure("payload_invalid", str(exc))
    from yoke_core.domain.db_helpers import connect
    from yoke_core.domain.review_watch_reads import lease_relay_checks

    conn = connect()
    try:
        try:
            actor_id = _authorize(conn, request, payload)
            checks = lease_relay_checks(
                conn,
                actor_id=actor_id,
                machine_id=payload.machine_id,
                project_ids=payload.projects,
                now=utc_now(),
            )
            conn.commit()
        except (SessionRelayError, ValueError) as exc:
            conn.rollback()
            return _failure(getattr(exc, "code", "review_checks_claim_failed"), str(exc))
    finally:
        conn.close()
    return HandlerOutcome(primary_success=True, result_payload={"checks": checks})


def handle_review_checks_report(request: FunctionCallRequest) -> HandlerOutcome:
    """Store each leased read, queue what changed, and deliver it."""
    if invalid := _target_failure(request):
        return invalid
    try:
        payload = ReviewChecksReportRequest.model_validate(request.payload or {})
    except Exception as exc:
        return _failure("payload_invalid", str(exc))
    from yoke_core.domain.db_helpers import connect
    from yoke_core.domain.review_watch import watched_requests
    from yoke_core.domain.review_watch_delivery import deliver_review_notices
    from yoke_core.domain.review_watch_reads import record_read

    now = utc_now()
    outcome: dict[str, Any] = {"recorded": 0, "notices": 0, "refused": []}
    conn = connect()
    try:
        try:
            _authorize(conn, request, payload)
        except (SessionRelayError, ValueError) as exc:
            conn.rollback()
            return _failure(getattr(exc, "code", "review_checks_report_failed"), str(exc))
        watching = {
            watch.public_ref: watch for watch in watched_requests(conn, payload.projects)
        }
        for result in payload.results:
            watch = watching.get(result.public_ref)
            if watch is None:
                outcome["refused"].append(
                    {"public_ref": result.public_ref, "reason": "review_watch_ended"}
                )
                continue
            seen = request_from_snapshot(result.request) if result.request else None
            if result.request and seen is None:
                code, error = "review_report_invalid", "the relay sent an unreadable request"
            else:
                code = result.error_code or ("" if seen else "review_read_failed")
                error = result.error or ("" if seen else "the relay reported no answer")
            added = record_read(
                conn, watch, now=now, request=seen,
                error_code=code, error=error, lease_id=result.lease_id,
            )
            if added is None:
                conn.rollback()
                outcome["refused"].append(
                    {"public_ref": result.public_ref, "reason": "review_lease_mismatch"}
                )
                continue
            conn.commit()
            outcome["recorded"] += 1
            outcome["notices"] += added
            try:
                deliver_review_notices(conn, watch.item_id, now=now)
                conn.commit()
            except Exception as exc:  # noqa: BLE001 - upkeep retries queued delivery
                conn.rollback()
                outcome.setdefault("delivery_errors", []).append(
                    {"public_ref": result.public_ref, "error": str(exc)}
                )
    finally:
        conn.close()
    return HandlerOutcome(primary_success=True, result_payload=outcome)


__all__ = ["handle_review_checks_claim", "handle_review_checks_report"]
