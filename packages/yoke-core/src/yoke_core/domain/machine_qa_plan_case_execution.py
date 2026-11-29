"""Client-local execution of one case inside a durable ordered QA plan."""

from __future__ import annotations

import sys
from typing import Any, Mapping

from yoke_contracts.api.function_call import ActorContext, TargetRef
from yoke_contracts.machine_qa_failures import (
    SSH_UNAVAILABLE,
    HostControlLocalError,
    host_control_failure,
)
from yoke_contracts.refusal_recovery import compose_refusal

from yoke_core.domain.golden_harness_refresh import refreshed_case_contract
from yoke_core.domain.machine_qa_plan_case_wait import waiting_case as _waiting_case
from yoke_core.domain.public_item_target import public_item_target


#: Local phases that fail before anything reaches the Test Machine.
PRE_HOST_PHASES = frozenset(
    {"power", "credential_materialization", "runner_registration"}
)


class MachinePlanCaseDispatchError(RuntimeError):
    """A plan-scoped host-control case cannot complete its protocol."""

    def __init__(
        self,
        message: str,
        *,
        host_contact_possible: bool = True,
        error_code: str | None = None,
        recovery_hint: str | None = None,
    ) -> None:
        self.reason = message
        rendered = f"{message} ({error_code})" if error_code else message
        if recovery_hint:
            rendered += compose_refusal(".", recovery=f"{recovery_hint}")
        super().__init__(rendered)
        self.host_contact_possible = host_contact_possible
        self.error_code = error_code
        self.recovery_hint = recovery_hint


def _case_failure(exc: Exception, *, phase: str) -> MachinePlanCaseDispatchError:
    """Keep a server refusal's own reason; name a local failure by phase only."""
    if isinstance(exc, MachinePlanCaseDispatchError):
        code, message, recovery = exc.error_code, exc.reason, exc.recovery_hint
    else:
        code, message, recovery = host_control_failure(exc, phase=phase)
    notes = "; ".join(getattr(exc, "__notes__", ()))
    return MachinePlanCaseDispatchError(
        f"{message}; {notes}" if notes else message,
        error_code=code,
        recovery_hint=recovery,
        host_contact_possible=getattr(
            exc,
            "host_contact_possible",
            not (
                isinstance(exc, HostControlLocalError) and exc.phase in PRE_HOST_PHASES
            ),
        ),
    )


def _require_controller_credentials(execution: Mapping[str, Any]) -> None:
    """Refuse before any host step when this controller lacks the host's key.

    The begun lease is custody only: the pre-host abort releases it unrestored.
    """
    from yoke_core.domain.host_control_runner import local_test_machine_credentials

    try:
        local_test_machine_credentials(str(execution["settings"]["resource_name"]))
    except HostControlLocalError as exc:
        raise _case_failure(exc, phase=exc.phase) from exc


def _report_selection(begun: Mapping[str, Any], execution: Mapping[str, Any]) -> None:
    reason = execution.get("selection_reason")
    if begun.get("selection_new") and reason:
        print(f"# qa plan run: {reason}", file=sys.stderr, flush=True)


def _dispatch(
    function_id: str,
    *,
    target: TargetRef,
    actor: ActorContext,
    payload: dict[str, Any],
    host_contact_possible: bool = True,
) -> dict[str, Any]:
    from yoke_core.domain.qa_plan_execution_checkin import (
        QaPlanCommunicationUnknown,
        deliver_plan_function,
    )
    from yoke_core.domain.qa_plan_execution_result_state import QaPlanExecutionError

    try:
        return deliver_plan_function(
            function_id=function_id,
            target=target,
            payload=payload,
            actor=actor,
        )
    except QaPlanCommunicationUnknown:
        raise
    except QaPlanExecutionError as exc:
        raise MachinePlanCaseDispatchError(
            str(exc),
            host_contact_possible=host_contact_possible,
        ) from exc


def _begin(target: TargetRef, actor: ActorContext, request: dict) -> dict[str, Any]:
    return _dispatch(
        "test_machine.plan_case.begin",
        target=target,
        actor=actor,
        payload=request,
        host_contact_possible=False,
    )


def execute_plan_machine_case(
    case: Mapping[str, Any],
    *,
    execution_id: str,
    ordinal: int,
    actor: ActorContext,
    test_machine: str | None = None,
) -> dict[str, Any]:
    """Run one server-issued host case without releasing the plan lease."""
    requirement_id = int(case.get("requirement_id") or 0)
    item_id = case.get("public_ref")
    deployment_run_id = case.get("deployment_run_id")
    if requirement_id < 1 or (
        bool(item_id) == bool(deployment_run_id)
        and not case.get("standalone_execution_id")
    ):
        raise MachinePlanCaseDispatchError(
            "plan-scoped Machine QA requires one subject and a requirement id"
        )
    target = (
        public_item_target(item_id)
        if item_id is not None
        else TargetRef(kind="global", project_id=case.get("project"))
    )
    request = {
        "execution_id": execution_id,
        "ordinal": int(ordinal),
        "requirement_id": requirement_id,
        **({"test_machine": test_machine} if test_machine else {}),
    }
    begun = _begin(target, actor, request)
    if begun.get("state") in {"blocked", "retained"}:
        return dict(begun["result"])
    if begun.get("state") == "waiting":
        return _waiting_case(begun, requirement_id, runner_id="host_control")
    execution = begun.get("execution")
    if begun.get("state") != "ready" or not isinstance(execution, dict):
        raise MachinePlanCaseDispatchError(
            "test_machine.plan_case.begin returned no execution contract"
        )
    _report_selection(begun, execution)
    _require_controller_credentials(execution)
    submission = None
    uncertain = False
    try:
        from yoke_core.domain.machine_qa_host_control import (
            register_test_machine_host_control,
        )
        from yoke_core.domain.machine_qa_local_execution import (
            execute_machine_case_contract,
        )

        try:
            execution = refreshed_case_contract(
                execution,
                plan_execution_id=execution_id,
                actor=actor,
                begin=lambda: _begin(target, actor, request),
            )
        except HostControlLocalError as exc:
            if exc.code != SSH_UNAVAILABLE:
                raise
            from yoke_contracts.machine_qa_execution import HostControlExecutionContract
            from yoke_core.domain.machine_qa_host_unreachable import (
                unreachable_submission,
            )

            submission = unreachable_submission(
                HostControlExecutionContract.model_validate(execution), exc
            )
        register_test_machine_host_control()
        if submission is None:
            submission = execute_machine_case_contract(
                execution,
                progress_callback=lambda: _dispatch(
                    "qa.plan_execution.heartbeat",
                    target=target,
                    actor=actor,
                    payload={"execution_id": execution_id},
                ),
            )
        from yoke_core.domain.qa_controller_candidate import stamp_submission

        stamp_submission(submission.payload)
        submitted = _dispatch(
            "test_machine.plan_case.submit",
            target=target,
            actor=actor,
            payload={**request, **submission.payload},
        )
    except Exception as exc:
        from yoke_core.domain.qa_plan_execution_checkin import communication_unknown

        uncertain = communication_unknown(exc) is not None
        raise _case_failure(exc, phase="plan_case_local_execution") from exc
    finally:
        if submission is not None and not uncertain:
            submission.cleanup_artifacts()
    if submitted.get("state") == "waiting":
        # SSH could not reach the host: it is now unhealthy and we are queued.
        return _waiting_case(submitted, requirement_id, runner_id="host_control")
    result = submitted.get("result")
    if not isinstance(result, dict):
        raise MachinePlanCaseDispatchError(
            "test_machine.plan_case.submit returned no case result"
        )
    if int(result.get("requirement_id") or 0) != requirement_id:
        raise MachinePlanCaseDispatchError(
            "test_machine.plan_case.submit returned the wrong requirement"
        )
    from yoke_core.domain.machine_qa_chain_restore import require_restored

    require_restored(submission.payload)
    if result.get("error_code") == "qa_host_abort_requested":
        raise MachinePlanCaseDispatchError(
            (
                "qa_host_abort_requested: host work stopped; restore evidence recorded; "
                "inspect the execution before restarting"
            )
        )
    return result


def execute_plan_agent_mission_case(
    case: Mapping[str, Any],
    *,
    execution_id: str,
    ordinal: int,
    actor: ActorContext,
    test_machine: str | None = None,
) -> dict[str, Any]:
    """Prepare one leased target and record its zero-artifact mission docket."""
    requirement_id = int(case.get("requirement_id") or 0)
    item_id = case.get("public_ref")
    deployment_run_id = case.get("deployment_run_id")
    if requirement_id < 1 or (
        bool(item_id) == bool(deployment_run_id)
        and not case.get("standalone_execution_id")
    ):
        raise MachinePlanCaseDispatchError(
            "plan-scoped agent mission requires one subject and a requirement id"
        )
    target = (
        public_item_target(item_id)
        if item_id is not None
        else TargetRef(kind="global", project_id=case.get("project"))
    )
    request = {
        "execution_id": execution_id,
        "ordinal": int(ordinal),
        "requirement_id": requirement_id,
        **({"test_machine": test_machine} if test_machine else {}),
    }
    begun = _begin(target, actor, request)
    if begun.get("state") in {"blocked", "retained"}:
        return dict(begun["result"])
    if begun.get("state") == "waiting":
        return _waiting_case(begun, requirement_id, runner_id="agent_mission")
    execution = begun.get("execution")
    if begun.get("state") != "ready" or not isinstance(execution, dict):
        raise MachinePlanCaseDispatchError(
            "test_machine.plan_case.begin returned no mission contract"
        )
    _report_selection(begun, execution)
    _require_controller_credentials(execution)
    try:
        execution = refreshed_case_contract(
            execution,
            plan_execution_id=execution_id,
            actor=actor,
            begin=lambda: _begin(target, actor, request),
        )
        from yoke_core.domain.machine_qa_host_control import (
            register_test_machine_host_control,
        )
        from yoke_core.domain.machine_qa_local_execution import (
            prepare_agent_mission_contract,
        )

        register_test_machine_host_control()
        prepared = prepare_agent_mission_contract(
            execution,
            progress_callback=lambda: _dispatch(
                "qa.plan_execution.heartbeat",
                target=target,
                actor=actor,
                payload={"execution_id": execution_id},
            ),
        )
        submitted = _dispatch(
            "test_machine.mission.ready",
            target=target,
            actor=actor,
            payload={**request, **prepared},
        )
    except Exception as exc:
        raise _case_failure(exc, phase="agent_mission_preparation") from exc
    result = submitted.get("result")
    if not isinstance(result, dict) or (
        int(result.get("requirement_id") or 0) != requirement_id
    ):
        raise MachinePlanCaseDispatchError(
            "test_machine.mission.ready returned an invalid case result"
        )
    from yoke_core.domain.agent_mission_preparation import preparation_failure_result

    preparation = prepared["preparation"]
    if preparation["error_code"] == "qa_host_abort_requested":
        raise MachinePlanCaseDispatchError(
            "qa_host_abort_requested: mission preparation stopped before its walk and "
            "recorded its starting_state_restore receipt; retry `yoke qa plan abort` "
            "for this subject to confirm settlement or read the recovery still owed"
        )
    return preparation_failure_result(result, preparation)


__all__ = [
    "MachinePlanCaseDispatchError",
    "execute_plan_machine_case",
    "execute_plan_agent_mission_case",
]
