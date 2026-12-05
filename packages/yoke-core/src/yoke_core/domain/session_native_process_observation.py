"""Durable machine evidence about a session's most recently known process.

The relay can prove that a process it recorded is gone.  That fact is not a
session-end decision when the session still holds authority, but it must stay
visible until something accounts for it.

Two things account for it.  Later activity proves a replacement process took
over.  And a native that exited normally under a session waiting on purpose
-- parked, awaiting a queue landing, or a turn already marked waiting whose
stamp belongs to the current episode -- is the ordinary end of a headless
command rather than a disappearance: that row is quiet by declaration, and
its own reason describes it better than an alarm does.  Mode remaining dash,
or a work claim still held, does not turn that completed wait into a
disappearance.  Nothing else accounts for anything — a non-zero exit, an
exit nobody measured, and a waiting stamp from a prior episode or with no
chronology, still read as gone, because hiding a later disappearance behind
a leftover wait is how a dead worker goes unnoticed.

A repeat of the same report accounts for nothing either.  A machine keeps its
record of a dead process until the control plane ends the session, so a
session kept alive by its claims is reported again on every poll.  Stamping
each of those reports with the moment it arrived made one old exit
permanently newer than every later resume, which is exactly how a session
that had demonstrably resumed kept reading as a fresh death.  The stamp
therefore names the death rather than the poll -- the native's own exit time
where the machine read one, and otherwise the time this session's first
report about that same process earned -- so activity since the death can
still supersede it.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Mapping

from yoke_contracts.session_control.relay_models import (
    AWAITING_SEAT_REPLY_STATUS,
    CLAIMS_HELD_STATUS,
    PARKED_STATUS,
)
from yoke_contracts.session_control.resume import RESUME_RELAY_SETTLEMENT_RESULTS
from yoke_contracts.session_control.wake_delivery import WAKE_DELIVERED_RESULT
from yoke_core.domain.session_message_types import (
    parse_timestamp,
    row_dict,
    timestamp,
    utc_now,
)
from yoke_contracts.timestamps import as_utc
from yoke_core.domain.db_helpers import instant_parameter
from yoke_core.domain.db_savepoint import savepoint
from yoke_core.domain.session_launch_settlement import record_launch_native_exit
from yoke_core.domain.session_launch_store import begin_mutation
from yoke_core.domain.session_mode import session_is_parked
from yoke_core.domain.session_process_presence import activity_supersedes_process_death
from yoke_core.domain.session_relay_evidence import merge_redacted_evidence
from yoke_core.domain.session_relay_storage import marker
from yoke_core.domain.session_relay_types import SessionRelayError
from yoke_core.domain.schema_harness_session_constants import (
    NATIVE_PROCESS_GONE_AT_COLUMN,
    NATIVE_PROCESS_GONE_EVIDENCE_COLUMN,
    NATIVE_PROCESS_EVIDENCE_COLUMN_DDL,
    NATIVE_PROCESS_INSTANT_COLUMN_DDL,
)


NATIVE_PROCESS_GONE_STATE = "gone"
#: What the reporting machine read from the native's own result.  Only a
#: measured zero says the command finished; an exit nobody captured says
#: nothing at all, and is never read as a clean one.
NATIVE_EXIT_CODE_KEY = "exit_code"
NORMAL_NATIVE_EXIT_CODE = 0
#: When the native exited, as the machine read it from the native's own
#: result. Present only for a launch whose diagnostic capture was readable.
NATIVE_EXIT_AT_KEY = "native_exit_at"


def _decoded_evidence(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        decoded = dict(value)
    else:
        try:
            decoded = json.loads(str(value or "{}"))
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
    result = dict(decoded) if isinstance(decoded, Mapping) else {}
    if result.get(NATIVE_EXIT_AT_KEY) is not None:
        result[NATIVE_EXIT_AT_KEY] = timestamp(
            parse_timestamp(result[NATIVE_EXIT_AT_KEY])
        )
    return result


def _process_identity(evidence: Mapping[str, Any]) -> tuple[tuple[str, ...], ...]:
    """What a report names, so a repeat about one death is recognizable."""
    starts = evidence.get("process_start_times")
    return (
        tuple(sorted(str(pid) for pid in evidence.get("pids") or ())),
        tuple(
            sorted(
                f"{pid}:{start}"
                for pid, start in (
                    starts.items() if isinstance(starts, Mapping) else ()
                )
            )
        ),
    )


def _stored_observation(
    conn: Any, session_id: str
) -> tuple[datetime | None, dict[str, Any]]:
    """The observation already on this session's row, if it carries one."""
    placeholder = marker(conn)
    row = conn.execute(
        f"SELECT {NATIVE_PROCESS_GONE_AT_COLUMN} AS observed_at, "
        f"{NATIVE_PROCESS_GONE_EVIDENCE_COLUMN} AS evidence "
        f"FROM harness_sessions WHERE session_id={placeholder}",
        (session_id,),
    ).fetchone()
    if row is None:
        return None, {}
    record = row_dict(row)
    return (
        parse_timestamp(record.get("observed_at")),
        _decoded_evidence(record.get("evidence")),
    )


def _exited_normally(evidence: Mapping[str, Any]) -> bool:
    """Whether the machine measured a native that finished its command."""
    code = evidence.get(NATIVE_EXIT_CODE_KEY)
    if isinstance(code, bool) or not isinstance(code, int):
        return False
    return code == NORMAL_NATIVE_EXIT_CODE and not evidence.get("containment_reason")


def _current_waiting_turn(row: Mapping[str, Any]) -> bool:
    """Waiting accounts for a death only when its stamp is this episode's.

    Stop/SessionEnd write waiting; UserPromptSubmit writes running. Activity
    strictly later than the death already superseded it before this runs.
    A wait with no ``turn_posture_at``, or one stamped before
    ``episode_started_at``, is a prior turn's leftover and cannot hide a
    later disappearance. Parked and landing waits are live session state
    and do not use this path.
    """
    if row.get("turn_posture") != "waiting":
        return False
    posture_at = parse_timestamp(row.get("turn_posture_at"))
    if posture_at is None:
        return False
    episode = parse_timestamp(row.get("episode_started_at"))
    return episode is None or posture_at >= episode


def record_native_process_gone(
    conn: Any,
    session_id: str,
    evidence: Mapping[str, Any],
    *,
    observed_at: datetime | None = None,
) -> dict[str, Any]:
    """Record a relay's verified-dead process evidence without committing.

    The stamp belongs to the death rather than to the report, and which death
    the row describes is decided before anything is written.

    A report about the process already recorded is the same death said again.
    Its own exit time, once the machine has read one, *corrects* the stamp an
    earlier report had to guess from its own arrival; with no exit time it
    keeps the time that first report earned.

    A report about a different process is a different death, and the row
    describes one.  The later death is the one that matters, so a report
    whose death predates what the row already carries is dropped whole --
    stamp and evidence together.  Keeping only its evidence would replace a
    crash with some older native's clean exit, which a declared wait then
    reads as accounted for.
    """
    arrival = parse_timestamp(observed_at)
    evidence = _decoded_evidence(evidence)
    stored_at, stored_evidence = _stored_observation(conn, session_id)
    identity = _process_identity(evidence)
    exited_at = parse_timestamp(evidence.get(NATIVE_EXIT_AT_KEY))
    if exited_at is not None:
        # The session row retains only its most recent death. The creating
        # launch can still learn its measured exit from an older report.
        begin_mutation(conn)
        with savepoint(conn, "record_launch_native_exit", owns=False):
            record_launch_native_exit(conn, session_id, evidence, exited_at=exited_at)
    death = as_utc(
        exited_at
        if exited_at is not None
        else (arrival if arrival is not None else utc_now())
    )
    if any(identity) and _process_identity(stored_evidence) == identity:
        stamp = death if exited_at is not None else (stored_at or death)
    elif stored_at and death < stored_at:
        return {
            "state": NATIVE_PROCESS_GONE_STATE,
            "observed_at": timestamp(stored_at),
            "evidence": stored_evidence,
        }
    else:
        stamp = death
    payload = json.dumps(dict(evidence), sort_keys=True, separators=(",", ":"))
    placeholder = marker(conn)
    conn.execute(
        f"UPDATE harness_sessions SET {NATIVE_PROCESS_GONE_AT_COLUMN}={placeholder}, "
        f"{NATIVE_PROCESS_GONE_EVIDENCE_COLUMN}={placeholder} "
        f"WHERE session_id={placeholder}",
        (instant_parameter(conn, stamp), payload, session_id),
    )
    from yoke_core.domain.session_wake_hold_recovery import recover_dead_native_holds

    recover_dead_native_holds(conn, session_id, evidence, death_at=stamp)
    return {
        "state": NATIVE_PROCESS_GONE_STATE,
        "observed_at": timestamp(stamp),
        "evidence": dict(evidence),
    }


def settlement_process_evidence(evidence: Mapping[str, Any] | None) -> dict[str, Any]:
    """Identity a wake-settlement report can record without the pid allowlist."""
    source = dict(evidence or {})
    payload: dict[str, Any] = {}
    pid = source.get("native_pid")
    if isinstance(pid, int) and pid > 0:
        payload["native_pid"] = pid
        payload["pids"] = [pid]
        start = source.get("process_start_time")
        if start:
            payload["process_start_times"] = {str(pid): str(start)}
    for key in (NATIVE_EXIT_CODE_KEY, NATIVE_EXIT_AT_KEY):
        if key in source:
            payload[key] = source[key]
    reason = source.get("containment_reason")
    if isinstance(reason, str) and reason.strip():
        payload["containment_reason"] = reason.strip()
    return payload


def record_settled_wake_exit(
    conn: Any,
    session_id: str,
    result_code: str,
    evidence: Mapping[str, Any] | None,
    now: datetime | str,
) -> None:
    """Record a wake's exit that arrives before its delivery is judged.

    A short turn exits before the claim marks it delivered; the next message
    still needs that death to wake on.
    """
    payload = settlement_process_evidence(evidence)
    if session_id and result_code in RESUME_RELAY_SETTLEMENT_RESULTS and "native_pid" in payload:
        record_native_process_gone(conn, session_id, payload, observed_at=parse_timestamp(now))


def absorb_completed_wake_report(
    conn: Any,
    attempt_id: str,
    row: Any,
    incoming_code: str,
    incoming_evidence: Mapping[str, Any] | None,
    now: datetime | str,
) -> dict[str, Any]:
    """Keep ``wake_delivered`` and record a later native-exit settlement."""
    stored_code = str(row[2] or "")
    if stored_code == incoming_code:
        return {"attempt_id": attempt_id, "result_code": incoming_code}
    if (
        stored_code != WAKE_DELIVERED_RESULT
        or incoming_code not in RESUME_RELAY_SETTLEMENT_RESULTS
    ):
        raise SessionRelayError("report_conflict", "wake attempt was already reported")
    placeholder = marker(conn)
    conn.execute(
        f"UPDATE session_message_attempts SET evidence={placeholder} "
        f"WHERE attempt_id={placeholder}",
        (merge_redacted_evidence(row[3], incoming_evidence), attempt_id),
    )
    session_id = str(row[5] or "")
    if session_id:
        record_native_process_gone(
            conn,
            session_id,
            settlement_process_evidence(incoming_evidence),
            observed_at=parse_timestamp(now),
        )
    conn.commit()
    return {"attempt_id": attempt_id, "result_code": stored_code}


def current_native_process_observation(
    row: Mapping[str, Any],
    *,
    landing_wait: bool = False,
    include_expected_exit: bool = False,
) -> dict[str, Any] | None:
    """Return process-gone evidence unless something accounts for the death.

    ``landing_wait`` is the caller's ``item_awaiting_landing`` fact from the
    holdings it already loaded; parked mode and current-episode waiting-turn
    posture are on the row itself.  A clean native exit after the turn
    already stopped is the wait, not a disappearance, even when mode is
    still dash and a claim is held.  It defaults to the alerting side, so a
    caller that never asked cannot silence an alarm by omission. Delivery
    callers set ``include_expected_exit``: a clean exit explains a wait,
    but still leaves no process to receive the next message.
    """
    observed = parse_timestamp(row.get(NATIVE_PROCESS_GONE_AT_COLUMN))
    if observed is None:
        return None
    if activity_supersedes_process_death(row, observed):
        return None
    evidence = _decoded_evidence(row.get(NATIVE_PROCESS_GONE_EVIDENCE_COLUMN))
    declared_wait = (
        landing_wait or session_is_parked(row.get("mode")) or _current_waiting_turn(row)
    )
    if not include_expected_exit and declared_wait and _exited_normally(evidence):
        return None
    return {
        "state": NATIVE_PROCESS_GONE_STATE,
        "observed_at": timestamp(observed),
        "evidence": evidence,
    }


__all__ = [
    "AWAITING_SEAT_REPLY_STATUS",
    "CLAIMS_HELD_STATUS",
    "NATIVE_EXIT_AT_KEY",
    "NATIVE_EXIT_CODE_KEY",
    "NATIVE_PROCESS_GONE_AT_COLUMN",
    "NATIVE_PROCESS_GONE_EVIDENCE_COLUMN",
    "NATIVE_PROCESS_GONE_STATE",
    "NATIVE_PROCESS_EVIDENCE_COLUMN_DDL",
    "NATIVE_PROCESS_INSTANT_COLUMN_DDL",
    "NORMAL_NATIVE_EXIT_CODE",
    "PARKED_STATUS",
    "current_native_process_observation",
    "record_native_process_gone",
    "absorb_completed_wake_report",
    "record_settled_wake_exit",
    "settlement_process_evidence",
]
