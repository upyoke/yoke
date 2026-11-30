"""Stage-ordered, client-local execution of materialized QA plan cases."""

from __future__ import annotations

from yoke_contracts.qa_case_starting_state import is_host_command, needs_test_machine
from yoke_core.domain.agent_mission_controller import execute_controller_mission
from yoke_core.domain.qa_plan_execution_abort_reason import member_removed
from yoke_core.domain.qa_plan_failed_run_walk import (
    close_failed_run,
    walks_past_failures,
    with_review_refusal,
)
from yoke_core.domain.qa_plan_execution_result_state import (
    QaPlanExecutionError,
    aggregate_state as _aggregate_state,
    case_failed,
    plan_order as _plan_order,
    plan_recovery,
)
from yoke_core.domain.qa_plan_message_yield import pause_for_messages, take_yield_instant
from yoke_core.domain.qa_plan_execution_continuation import continuation_abort_reason
from yoke_core.domain.machine_qa_case_machine import resolve_case_machine
from yoke_core.domain.qa_plan_command_case import begin_command_host, command_liveness
from yoke_core.domain.qa_plan_host_free_cases import (
    run_host_free_cases_while_waiting,
    waiting_recovery,
)


def execute_begun_plan(
    *,
    execution,
    begun,
    target,
    resolved_actor,
    transition_id,
    expected_branch,
    expected_sha,
    timeout_seconds,
    checkout_path,
    allow_tree_mismatch,
    call_plan_function,
):
    _call_plan_function = call_plan_function
    execution_id = str(execution["execution_id"])
    requirements = begun.requirements
    cursor = begun.cursor
    resolved_base_url = begun.resolved_base_url
    from yoke_core.domain.qa_plan_execution_checkin import (
        checkin_busy,
        checkin_refused,
        communication_unknown,
        paused_result,
        stop_if_told,
    )

    yield_since = take_yield_instant(execution)
    deliveries = []
    recorded_results = begun.recorded_results
    results = [dict(result) for result in recorded_results]
    walk = {
        "call": _call_plan_function,
        "execution": execution,
        "target": target,
        "actor": resolved_actor,
        "results": results,
    }
    state = "passed"
    failed_cases: list[int] = []
    raised = False
    for recorded in recorded_results:
        state = _aggregate_state(state, recorded)
        if case_failed(recorded):
            failed_cases.append(int(recorded["requirement_id"]))
    from yoke_core.domain.qa_case_execution import execute_case_context

    def _execute_local(requirement):
        if requirement.get("delegated_walk") and is_host_command(requirement):
            requirement = {**requirement, "plan_execution_id": execution_id}
        return execute_case_context(
            requirement,
            base_url=resolved_base_url,
            expected_branch=expected_branch,
            expected_sha=expected_sha,
            timeout_seconds=timeout_seconds,
            checkout_path=checkout_path,
            allow_tree_mismatch=allow_tree_mismatch,
            actor=resolved_actor,
            **command_liveness(requirement, _check_in),
        )

    def _check_in(messages_since=""):
        counted = {"messages_since": messages_since} if messages_since else {}
        checked = _call_plan_function(
            function_id="qa.plan_execution.heartbeat",
            target=target,
            payload={"execution_id": execution_id, **counted},
            actor=resolved_actor,
        )
        if checked.get("delivery"):
            deliveries.append(checked["delivery"])
        stop_if_told(checked, execution)
        return int(checked.get("deliverable_messages") or 0) if counted else 0

    def _record(ordinal, normalized):
        _call_plan_function(
            function_id="qa.plan_execution.advance",
            target=target,
            payload={
                "execution_id": execution_id,
                "ordinal": ordinal,
                "requirement_id": int(normalized["requirement_id"]),
                "result": normalized,
            },
            actor=resolved_actor,
        )

    # Host-free cases recorded ahead while an earlier walk queued for a host.
    done_ordinals = set(begun.recorded_ordinals)
    for ordinal in range(cursor, len(requirements)):
        if ordinal in done_ordinals:
            continue
        requirement = requirements[ordinal]
        requirement_id = int(requirement["requirement_id"])
        order = _plan_order(requirement)
        phase = "checkin"
        try:
            recorded_here = len(results) > len(recorded_results)
            waiting = _check_in(yield_since if recorded_here else "")
            if waiting and (
                yielded := pause_for_messages(waiting, cursor=ordinal, **walk)
            ):
                return yielded
            phase = "case"
            case_machine = resolve_case_machine(requirement, begun.selected_machine)
            machine_options = {"test_machine": case_machine} if case_machine else {}
            if requirement.get("runner_id") == "host_control":
                from yoke_core.domain.machine_qa_plan_case_execution import (
                    execute_plan_machine_case,
                )

                result = execute_plan_machine_case(
                    requirement,
                    execution_id=execution_id,
                    ordinal=ordinal,
                    actor=resolved_actor,
                    **machine_options,
                )
                advance_result = False
            elif requirement.get("runner_id") == "agent_mission":
                from yoke_core.domain.machine_qa_plan_case_execution import (
                    execute_plan_agent_mission_case,
                )

                runner = (
                    execute_plan_agent_mission_case
                    if needs_test_machine(requirement)
                    else execute_controller_mission
                )
                options = (
                    machine_options
                    if needs_test_machine(requirement)
                    else {"target": target, "call": _call_plan_function}
                )
                result = runner(
                    requirement,
                    execution_id=execution_id,
                    ordinal=ordinal,
                    actor=resolved_actor,
                    **options,
                )
                advance_result = False
            else:
                result = None
                if is_host_command(requirement):
                    result = begin_command_host(
                        requirement,
                        execution_id=execution_id,
                        ordinal=ordinal,
                        target=target,
                        actor=resolved_actor,
                        **machine_options,
                    )
                advance_result = result is None
                if advance_result:
                    result = _execute_local(requirement)
            if int(result.get("requirement_id") or 0) != requirement_id:
                raise QaPlanExecutionError(
                    f"case runner returned the wrong requirement for {requirement_id}"
                )
            normalized = {**order, **result}
            phase = "recording"
            if advance_result:
                _record(ordinal, normalized)
        except BaseException as exc:
            if unknown := communication_unknown(exc):
                return paused_result(
                    error=unknown, phase=phase, cursor=ordinal, **walk
                )
            if checkin_busy(exc) or (phase == "checkin" and checkin_refused(exc)):
                return {
                    "execution_id": execution_id,
                    "state": "blocked_on_precondition",
                    "reason": "qa_checkin_refused",
                    "results": results,
                    "recovery": str(exc),
                }
            try:
                closed = _call_plan_function(
                    function_id="qa.plan_execution.abort",
                    target=target,
                    payload={
                        "execution_id": execution_id,
                        "reason": continuation_abort_reason(execution, exc),
                    },
                    actor=resolved_actor,
                )
            except QaPlanExecutionError as abort_exc:
                raise QaPlanExecutionError(
                    f"QA case failed: {exc}; execution {execution_id} could not close: "
                    f"{abort_exc}. Abort that execution, then retry the corrected plan"
                ) from abort_exc
            if not isinstance(exc, Exception):
                raise
            raised = True
            if member_removed(closed):
                # Membership removal interrupted the case.
                results.append(
                    {
                        "requirement_id": requirement_id,
                        **order,
                        "case_outcome": "removed",
                    }
                )
                state = "removed"
                break
            results.append(
                {
                    "requirement_id": requirement_id,
                    **order,
                    "case_outcome": "error",
                    "error": str(exc),
                }
            )
            state = "error"
            break
        results.append(normalized)
        state = _aggregate_state(state, normalized)
        # Record inheriting followers as blocked; the next chain resets itself.
        if case_failed(normalized):
            failed_cases.append(requirement_id)
        if _aggregate_state("passed", normalized) == "waiting":
            if begun.host_free_cases_ahead:
                # Run host-free cases before parking, retaining the queue place.
                ran, skipped = run_host_free_cases_while_waiting(
                    requirements=requirements,
                    after_ordinal=ordinal,
                    done_ordinals=done_ordinals,
                    execute_case=_execute_local,
                    record_result=_record,
                    check_in=_check_in,
                )
                failed_cases.extend(
                    int(row["requirement_id"]) for row in ran if case_failed(row)
                )
                results[-1:-1] = ran
                normalized["recovery"] = waiting_recovery(
                    normalized.get("recovery"), ran, skipped
                )
            state = "waiting"
            break

    closing = bool(failed_cases) and not raised and state != "waiting"
    walk_failed = closing and walks_past_failures(execution, requirements, results)
    close = {
        "target": target,
        "execution_id": execution_id,
        "failed_cases": failed_cases,
        "actor": resolved_actor,
    }
    if closing and not walk_failed:
        state = close_failed_run(_call_plan_function, state=state, **close)

    review_bundle = review_refusal = None
    if len(results) == len(requirements) and (
        walk_failed or state not in {"failed", "error", "waiting", "removed"}
    ):
        try:
            review = _call_plan_function(
                function_id="qa.plan_review.begin",
                target=target,
                payload={"execution_id": execution_id},
                actor=resolved_actor,
            )
            review_bundle = review.get("review_bundle")
            if review_bundle is not None:
                state = review["state"]
            elif walk_failed:
                state = close_failed_run(_call_plan_function, state=state, **close)
            else:
                _call_plan_function(
                    function_id="qa.plan_execution.complete",
                    target=target,
                    payload={"execution_id": execution_id},
                    actor=resolved_actor,
                )
        except QaPlanExecutionError as exc:
            if unknown := communication_unknown(exc):
                if unknown.function_id in {
                    "qa.plan_execution.complete",
                    "qa.plan_review.submit",
                }:
                    raise
                return paused_result(
                    error=unknown, phase="review", cursor=len(requirements), **walk
                )
            if not walk_failed:
                raise
            # A refused review must not strand the failed run active.
            state = close_failed_run(_call_plan_function, state=state, **close)
            review_refusal = str(exc)

    return {
        "execution_id": execution_id,
        "checkin_delivery": deliveries,
        "remaining_requirement_count": execution.get("remaining_requirement_count"),
        "item_id": (
            int(execution["item_id"]) if execution.get("item_id") is not None else None
        ),
        "deployment_run_id": execution.get("deployment_run_id"),
        "standalone_plan_id": execution.get("standalone_plan_id"),
        "deployment_stage": execution.get("deployment_stage"),
        "deployment_member_item_id": execution.get("deployment_member_item_id"),
        "transition_id": transition_id,
        "state": state,
        # A completed capture awaiting its independent review carries no QA
        # verdict yet; the reviewer's submitted batch is the verdict.
        "review_status": "pending" if review_bundle is not None else None,
        "requirement_count": len(requirements),
        "executed_count": len(results),
        "results": results,
        "review_bundle": review_bundle,
        "recovery": with_review_refusal(
            plan_recovery(state, failed_cases, results, raised=raised), review_refusal
        ),
    }
