"""Validate a submitted operation result against the contract that issued it.

A result is only evidence if it answers the question that was asked. Each
operation therefore states what its rows must be -- the issued check sequence
for verification, the issued baseline for a reset, the issued destination for a
capture, every bridge capability in order for a diagnosis -- so a client cannot
record a verdict about work the server never authorized.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from yoke_contracts.api.function_call import FunctionError, HandlerOutcome
from yoke_contracts.machine_qa_execution import (
    BRIDGE_DIAGNOSE_OPERATION,
    GOLDEN_CAPTURE_OPERATION,
    HostControlExecutionContract,
    RESET_OPERATION,
    VERIFICATION_CHECKS,
    VERIFY_OPERATION,
)
from yoke_contracts.machine_qa_terminal_bridge import TERMINAL_BRIDGE_CHECKS
from yoke_core.domain.machine_qa_submission_artifacts import (
    ensure_secret_free_result,
)


def _named_rows(checks: Sequence[Mapping[str, Any]]) -> tuple[list[str], list[bool]]:
    names: list[str] = []
    outcomes: list[bool] = []
    for check in checks:
        if not isinstance(check.get("name"), str):
            raise ValueError("result row is missing its registered name")
        if not isinstance(check.get("ok"), bool):
            raise ValueError("result row is missing its boolean result")
        names.append(str(check["name"]))
        outcomes.append(bool(check["ok"]))
    return names, outcomes


def _require_status(
    *,
    status: str,
    error_code: str | None,
    outcomes: Sequence[bool],
) -> None:
    if status == "verified":
        if not all(outcomes) or error_code is not None:
            raise ValueError("a passing result cannot carry a failed row")
    elif not str(error_code or "").strip() or all(outcomes):
        raise ValueError("a failing result must identify what failed")


def _validate_verification(
    parsed: Any,
    contract: HostControlExecutionContract,
) -> None:
    expected = [*contract.checks, *contract.baselines]
    names, outcomes = _named_rows(parsed.checks)
    if not names or names != expected[: len(names)]:
        raise ValueError("result does not follow the issued check sequence")
    if parsed.status == "verified" and names != expected:
        raise ValueError("verified result must pass every issued check")
    _require_status(
        status=parsed.status,
        error_code=parsed.error_code,
        outcomes=outcomes,
    )
    if parsed.status == "error" and (
        names[outcomes.index(False)] == VERIFICATION_CHECKS[0]
        and outcomes.index(False) != len(outcomes) - 1
    ):
        # Only the transport check is a precondition for the rest; a failure
        # there ends the sequence, while a later failure keeps going so the
        # host baselines still run.
        raise ValueError("a failed transport check ends the verification sequence")


def _validate_single_row(
    parsed: Any,
    *,
    expected_name: str,
) -> None:
    names, outcomes = _named_rows(parsed.checks)
    if names != [expected_name]:
        raise ValueError(f"result must report exactly {expected_name!r}")
    _require_status(
        status=parsed.status,
        error_code=parsed.error_code,
        outcomes=outcomes,
    )


def _validate_diagnosis(parsed: Any, contract: HostControlExecutionContract) -> None:
    from yoke_contracts.machine_qa_host_control import (
        NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS,
        PERSISTENT_TERMINAL_BRIDGE_CHECKS,
    )

    names, outcomes = _named_rows(parsed.checks)
    expected = {
        "macos": TERMINAL_BRIDGE_CHECKS,
        "windows": NATIVE_WINDOWS_TERMINAL_BRIDGE_CHECKS,
    }.get(contract.settings["os"], PERSISTENT_TERMINAL_BRIDGE_CHECKS)
    if names != list(expected):
        raise ValueError(
            "a bridge diagnosis reports every registered capability in order"
        )
    _require_status(
        status=parsed.status,
        error_code=parsed.error_code,
        outcomes=outcomes,
    )


def validate_operation_result(
    parsed: Any,
    contract: HostControlExecutionContract,
) -> None:
    """Refuse any result the issued contract did not ask for."""
    if parsed.operation == VERIFY_OPERATION:
        _validate_verification(parsed, contract)
    elif parsed.operation == RESET_OPERATION:
        _validate_single_row(parsed, expected_name=contract.baselines[0])
    elif parsed.operation == GOLDEN_CAPTURE_OPERATION:
        _validate_single_row(parsed, expected_name=GOLDEN_CAPTURE_OPERATION)
    elif parsed.operation == "screenshot":
        _validate_single_row(parsed, expected_name="screenshot")
        if (
            parsed.status == "verified"
            and parsed.checks[0].get("os") != contract.settings["os"]
        ):
            raise ValueError("screenshot OS differs from its issued machine contract")
        from yoke_core.domain.machine_qa_screenshot_artifact import (
            validate_screenshot,
        )

        validate_screenshot(parsed)
    elif parsed.operation == BRIDGE_DIAGNOSE_OPERATION:
        _validate_diagnosis(parsed, contract)
    else:
        raise ValueError(
            f"{parsed.operation!r} is not an operator-run test-machine operation"
        )
    if parsed.operation != "screenshot" and parsed.artifacts:
        raise ValueError("only screenshot operations carry artifacts")
    ensure_secret_free_result(parsed.model_dump(mode="json"))


def _named(row: Mapping[str, Any], key: str) -> str | None:
    """Return a row's own text field, else one nested step's (a reset nests its probes).

    Only secret-free text is echoed: the receipt may be refused for carrying
    private material, and the refusal must not repeat it.
    """
    for value in (row, *(v for v in row.values() if isinstance(v, Mapping))):
        text = value.get(key)
        if isinstance(text, str) and text.strip():
            try:
                ensure_secret_free_result(text)
            except ValueError:
                return None
            return text
    return None


def submission_refusal(parsed: Any, exc: Exception) -> HandlerOutcome:
    """Refuse a receipt while still naming what the host itself reported.

    A refused receipt is not recorded, so this message is the only place the
    operator sees the host's failure; dropping it leaves a reset that failed
    for a reason nobody can read.
    """
    rows = [row for row in parsed.checks if isinstance(row, Mapping)]
    # The failed row, else the only evidence there is: a refused receipt may
    # be one whose rows all claim to pass.
    failed = next((row for row in rows if row.get("ok") is not True), None) or (
        rows[0] if rows else {}
    )
    reported = parsed.error_code or _named(failed, "reason")
    detail = _named(failed, "reason") or _named(failed, "detail")
    message = f"{parsed.operation} receipt refused: {exc}"
    if reported:
        message += f"; the host reported {reported}"
        if detail and detail != reported:
            message += f" ({detail})"
    return HandlerOutcome(
        primary_success=False,
        error=FunctionError(
            code="test_machine_operation_submit_failed",
            message=message,
            jsonpath="$.payload",
            recovery_hint=_named(failed, "recovery")
            or (
                f"Repair the failure the host reported, then rerun `yoke test-machine "
                f"{parsed.operation.replace('_', '-')}`; this receipt was not recorded."
            ),
        ),
    )


__all__ = ["submission_refusal", "validate_operation_result"]
