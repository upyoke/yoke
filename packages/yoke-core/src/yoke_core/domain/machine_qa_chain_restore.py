"""Credential-local reset and restore around one machine-run case chain.

The runner resets the Test Machine to a chain's declared baseline before the
chain's first case and restores that baseline after the chain's last case —
or after an unsuccessful capture, since its inheriting followers will not
run. Successful captures awaiting independent review preserve intermediate
state without receiving a verdict.
"""

from __future__ import annotations

from typing import Any

STARTING_STATE_RESTORE = "starting_state_restore"
STARTING_STATE_RESET_FAILED = "starting_state_reset_failed"
STARTING_STATE_RESTORE_FAILED = "starting_state_restore_failed"


def failed_baseline_probe(evidence: dict[str, Any]) -> dict[str, Any] | None:
    """Find the last failed probe in one layer of baseline evidence."""
    rows = [row for row in evidence.get("probes") or [] if isinstance(row, dict)]
    return next((row for row in reversed(rows) if row.get("ok") is False), None)


def baseline_receipt(
    name: str, reach: Any, *, failure_code: str = STARTING_STATE_RESTORE_FAILED
) -> dict[str, Any]:
    """Evidence for one baseline the runner tried to reach."""
    try:
        reached = reach(name)
    except Exception as exc:  # the receipt carries the failure; callers decide
        return {
            "baseline": name,
            "ok": False,
            "error_code": failure_code,
            "diagnostic": f"{type(exc).__name__}: {exc}",
        }
    return {
        "baseline": name,
        "ok": bool(reached.ok),
        "error_code": reached.error_code,
        "evidence": reached.evidence,
    }


def capture_allows_chain(result: Any) -> bool:
    """Mechanical completion permits continuation, never early acceptance."""
    return (
        result.get("case_outcome") in {"passed", "needs_review"}
        and not result.get("error_code")
        and result.get("verdict") not in {"fail", "error", "blocked", "waiting"}
        and result.get("execution_status") != "capture_failed"
    )


def restore_due(case: Any, case_outcome: str | None, **capture: Any) -> bool:
    """Whether the machine goes back to the chain's start after this case."""
    return bool(case.ends_chain) or not capture_allows_chain(
        {"case_outcome": case_outcome, **capture}
    )


def restore_chain_start(case: Any, reach: Any, *, test_machine: str) -> dict[str, Any]:
    """Restore the chain's starting state and return the evidence to record."""
    receipt = baseline_receipt(str(case.host_baseline), reach)
    if not receipt["ok"]:
        receipt["recovery"] = (
            f"Test Machine {test_machine!r} was not returned to "
            f"{case.host_baseline!r}; run `yoke test-machine reset "
            f"--test-machine {test_machine} --baseline "
            f"{case.host_baseline}` before the next machine QA run uses it"
        )
    return {"restored": bool(receipt["ok"]), **receipt}


def restore_summary(restore: dict[str, Any]) -> str:
    """One line naming what the restore did, for refusals and notes."""
    if restore.get("restored"):
        return f"starting state restored to {restore['baseline']!r}"
    return (
        f"starting state restore to {restore['baseline']!r} failed "
        f"({restore.get('error_code') or 'unknown'}); {restore['recovery']}"
    )


def require_restored(payload: dict[str, Any]) -> None:
    """Stop the plan when a submitted case's chain could not be put back.

    The result is already recorded with the failed restore in its evidence;
    the next case must not start on a machine whose state nobody knows.
    """
    from yoke_core.domain.machine_qa_plan_case_execution import (
        MachinePlanCaseDispatchError,
    )

    for row in payload.get("results") or ():
        restore = (row.get("evidence") or {}).get(STARTING_STATE_RESTORE)
        if (
            isinstance(restore, dict)
            and "baseline" in restore
            and not restore.get("restored")
        ):
            raise MachinePlanCaseDispatchError(
                restore_summary(restore),
                error_code=STARTING_STATE_RESTORE_FAILED,
            )


__all__ = [
    "STARTING_STATE_RESET_FAILED",
    "STARTING_STATE_RESTORE",
    "STARTING_STATE_RESTORE_FAILED",
    "baseline_receipt",
    "capture_allows_chain",
    "failed_baseline_probe",
    "require_restored",
    "restore_chain_start",
    "restore_due",
    "restore_summary",
]
