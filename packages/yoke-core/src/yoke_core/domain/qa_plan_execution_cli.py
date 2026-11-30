"""Engine-owned CLI for ordered materialized QA plan execution."""

from __future__ import annotations

import argparse
from yoke_core.domain.json_helper import dumps_compact
import os
import shlex
import sys
from typing import Any, List, Optional

from yoke_core.domain.qa_case_execution_cli import WAITING_RETRY_EXIT
from yoke_core.domain.qa_plan_execution_cli_help import QA_PLAN_RUN_EPILOG
from yoke_core.domain.qa_plan_message_yield import resume_arguments
from yoke_core.domain.watch_message_yield import MESSAGE_PENDING_STATE
from yoke_core.domain.watch_runner import MESSAGE_YIELD_EXIT
from yoke_contracts.qa_requirement_replacement import add_replaces_argument
from yoke_core.domain.qa_plan_execution import (
    QaPlanExecutionError,
    execute_plan,
)

AGENT_REVIEW_REQUIRED_EXIT = 12

_REPORTED_CASE_FIELDS = (
    ("case", "case_key"),
    ("outcome", "case_outcome"),
    ("verdict", "verdict"),
    ("exit_code", "exit_code"),
    ("error", "error"),
)


def _report_case_failures(result: dict[str, Any]) -> None:
    """Show each non-passing case and any recovery step beside the JSON result."""
    from yoke_core.domain.qa_plan_execution_result_state import aggregate_state

    for case in result.get("results") or []:
        if not isinstance(case, dict) or aggregate_state("passed", case) == "passed":
            continue
        fields = [f"requirement={case.get('requirement_id')}"]
        fields.extend(
            f"{label}={case[key]}"
            for label, key in _REPORTED_CASE_FIELDS
            if case.get(key) not in (None, "")
        )
        print(f"# qa plan run: {' '.join(fields)}", file=sys.stderr, flush=True)
    if result.get("recovery"):
        print(f"yoke qa plan run: {result['recovery']}", file=sys.stderr)


def _review_connection_env() -> str:
    explicit = os.environ.get("YOKE_ENV", "").strip()
    if explicit:
        return explicit
    from yoke_contracts.machine_config.runtime import active_env

    return active_env()


def _qualify_review_dispatch(result: dict[str, Any]) -> None:
    bundle = result.get("review_bundle")
    if not isinstance(bundle, dict):
        return
    dispatch = bundle.get("dispatch")
    if not isinstance(dispatch, dict):
        raise QaPlanExecutionError("QA review bundle lacks a dispatch contract")
    authority = dispatch.get("authority")
    if not isinstance(authority, dict) or authority.get("state") != "bound":
        raise QaPlanExecutionError("QA review bundle lacks immutable target authority")
    connection_env = _review_connection_env()
    authority["connection_env"] = connection_env
    # A handed-off execution's walker commands run on the same candidate runtime.
    runtime = result.get("controller_runtime") or {}
    executable = shlex.quote(str(runtime.get("executable") or "yoke"))
    prefix = f"{executable} --env {shlex.quote(connection_env)}"
    commands = dispatch.get("artifact_read_commands")
    if not isinstance(commands, list) or any(
        not isinstance(command, str) or not command.startswith("yoke ")
        for command in commands
    ):
        raise QaPlanExecutionError(
            "QA review bundle lacks typed artifact-read commands"
        )
    dispatch["artifact_read_commands"] = [
        command.replace("yoke ", f"{prefix} ", 1) for command in commands
    ]
    walkers = dispatch.get("walker_dispatches") or []
    if not isinstance(walkers, list):
        raise QaPlanExecutionError("QA review bundle has invalid walker dispatches")
    from yoke_core.domain.qa_review_connection_commands import qualify_walkers

    qualify_walkers(walkers, prefix)
    submit = dispatch.get("submit_command")
    if not isinstance(submit, str) or not submit.startswith("yoke "):
        raise QaPlanExecutionError(
            "QA review bundle lacks a typed verdict submission command"
        )
    dispatch["submit_command"] = submit.replace("yoke ", f"{prefix} ", 1)
    dispatch["prompt"] = (
        f"{str(dispatch.get('prompt') or '').strip()} Use the exact Yoke "
        f"connection `{connection_env}` carried by this handoff for every "
        "registered read and submission; do not use the ambient connection."
        + (
            f" Run each command with its exact executable {executable}: it is "
            "this release run's candidate controller, not the installed CLI."
            if runtime.get("executable")
            else ""
        )
    )


def run(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke qa plan run",
        description="Execute ordered QA cases through their registered runners.",
        epilog=QA_PLAN_RUN_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--item", help="Item whose attached plans to run.")
    parser.add_argument(
        "--deployment-run-id",
        help=(
            "Deployment run whose QA to run. With --item --stage, the run "
            "holding that item's stage QA when more than one could."
        ),
    )
    parser.add_argument("--stage", help="Deployment stage to run QA for.")
    parser.add_argument("--transition", help="Workflow transition of the item's plans.")
    parser.add_argument("--plan", help="QA plan to run.")
    parser.add_argument("--partition", help="One partition key from yoke qa plan partitions.")
    parser.add_argument("--project", help="Project that owns the plan.")
    parser.add_argument("--base-url", default="", help="Base URL the cases test.")
    parser.add_argument(
        "--test-machine",
        metavar="TEST_MACHINE",
        help="Pin Machine QA cases to one registered host matching every case. Resume commands omit this pin; the scheduler retains each platform’s recorded host. Corrected cases retain their failed attempt host through scheduling.",
    )
    parser.add_argument("--expected-branch", help="Branch the checkout must be on.")
    parser.add_argument("--expected-sha", help="Commit the checkout must be at.")
    parser.add_argument("--timeout-seconds", type=int, help="Time limit in seconds.")
    parser.add_argument(
        "--checkout-path",
        help="Use this checkout; deployment cases check out their recorded candidate.",
    )
    parser.add_argument(
        "--allow-tree-mismatch",
        action="store_true",
        help="Allow a resolved checkout outside this session's claimed worktree.",
    )
    parser.add_argument(
        "--continue-mission",
        action="store_true",
        help=(
            "Resume a mission walk the stale sweep settled while parked; "
            "refused unless the subject's most recent execution ended that way."
        ),
    )
    parser.add_argument(
        "--resume-execution-id",
        help="Re-enter this exact live execution after a communication pause; validate custody without creating a campaign.",
    )
    parser.add_argument(
        "--recovery-file",
        help="Saved unknown-check-in receipt used to confirm a safe pause after connectivity returns.",
    )
    add_replaces_argument(parser)
    parser.add_argument("--session-id", help="Session making the call.")
    parsed = parser.parse_args(args)
    if parsed.resume_execution_id and parsed.replaces:
        parser.error("--resume-execution-id cannot replace cases")
    if parsed.resume_execution_id and parsed.partition:
        parser.error("--resume-execution-id already identifies its partition")
    if parsed.continue_mission and not parsed.resume_execution_id:
        parser.error("--continue-mission requires --resume-execution-id")
    if parsed.recovery_file and not parsed.resume_execution_id:
        parser.error("--recovery-file requires --resume-execution-id")
    if parsed.item and parsed.deployment_run_id and not parsed.stage:
        parser.error("--item with --deployment-run-id requires --stage")
    if parsed.resume_execution_id and parsed.deployment_run_id:
        parser.error(
            "resume resolves ownership from --resume-execution-id; omit --deployment-run-id"
        )
    standalone = not parsed.item and not parsed.deployment_run_id
    if (
        standalone
        and not parsed.resume_execution_id
        and (not parsed.plan or not parsed.project)
    ):
        parser.error("standalone run requires --plan PLAN --project P")
    laneless_walk = parsed.item and parsed.transition and (
        parsed.partition or parsed.resume_execution_id
    )
    if bool(parsed.expected_branch) != bool(parsed.expected_sha) and not standalone and not (
        laneless_walk and parsed.expected_sha
    ):
        parser.error(
            "--expected-branch and --expected-sha must be paired; only a delegated "
            "--partition walk of an item with no checkout lane passes --expected-sha alone"
        )
    if parsed.item and not (
        parsed.transition or parsed.stage or parsed.resume_execution_id
    ):
        parser.error("--item requires --transition or --stage")
    if parsed.item and parsed.plan and not parsed.stage:
        parser.error("--item uses attached plans and does not accept --plan")
    if parsed.deployment_run_id and not parsed.plan and not parsed.stage:
        parser.error("--deployment-run-id requires --plan")
    if parsed.deployment_run_id and parsed.transition:
        parser.error("--deployment-run-id does not accept --transition")
    if standalone and (parsed.stage or parsed.transition or parsed.replaces):
        parser.error("standalone run does not accept transition, stage or replacements")
    if parsed.replaces and not (parsed.deployment_run_id or parsed.stage):
        parser.error(
            "--replaces declares at materialization. Retain the failed case and add a "
            "distinct corrected key. If absent from the stable item snapshot, first run "
            "yoke qa plan rematerialize --item PREFIX-N --transition T --project P; "
            "then yoke qa plan materialize --item PREFIX-N --transition T --project P "
            "--replaces CORRECTED_KEY=FAILED_ID. Refresh updates rows, adds eligible cases "
            "and retires removed cases. "
            "For corrected code under the same case, retry without --replaces."
        )

    from yoke_contracts.runtime_ports.structured_dispatch import get_structured_dispatch
    build_actor = get_structured_dispatch().build_actor

    actor = build_actor(session_id=parsed.session_id)
    try:
        result = execute_plan(
            public_ref=parsed.item,
            transition_id=parsed.transition,
            deployment_run_id=parsed.deployment_run_id,
            deployment_stage=parsed.stage,
            plan=parsed.plan,
            partition=parsed.partition,
            project=parsed.project,
            base_url=parsed.base_url,
            test_machine=parsed.test_machine,
            expected_branch=parsed.expected_branch,
            expected_sha=parsed.expected_sha,
            timeout_seconds=parsed.timeout_seconds,
            checkout_path=parsed.checkout_path,
            allow_tree_mismatch=parsed.allow_tree_mismatch,
            continue_mission=parsed.continue_mission,
            resume_execution_id=parsed.resume_execution_id,
            recovery_file=parsed.recovery_file,
            replacements=parsed.replaces,
            actor=actor,
        )
    except QaPlanExecutionError as exc:
        print(f"yoke qa plan run: {exc}", file=sys.stderr)
        return 2
    if result.get("state") == MESSAGE_PENDING_STATE:
        result["resume_args"] = resume_arguments(parsed, result["execution_id"])
    return report_plan_result(result)


def report_plan_result(result: dict[str, Any]) -> int:
    """Render a plan continuation identically for plan and single-mission runs."""
    if result.get("state") in {"walking", "awaiting_walk_review"}:
        try:
            _qualify_review_dispatch(result)
        except QaPlanExecutionError as exc:
            print(f"yoke qa plan run: {exc}", file=sys.stderr)
            return 2
    _report_case_failures(result)
    print(dumps_compact(result))
    if result.get("review_status") == "settled":
        print(
            "QA review already passed; reprinted the recorded passing "
            "verdicts without a new capture.",
            file=sys.stderr,
        )
    state = result.get("state")
    if state == MESSAGE_PENDING_STATE:
        return MESSAGE_YIELD_EXIT
    if state in {"waiting", "outcome_unknown"}:
        return WAITING_RETRY_EXIT
    if state in {"walking", "awaiting_walk_review"}:
        print(
            (
                "QA mission docket prepared; no product proof captured yet. "
                "Walk each mission in walker_dispatches, attach what the "
                "product did with `yoke qa artifact add`, then submit the "
                "complete verdict batch citing that proof."
                if state == "walking"
                else "QA capture complete; verdict pending. Follow the "
                "returned bundle instructions and submit the complete "
                "verdict batch."
            ),
            file=sys.stderr,
        )
        return AGENT_REVIEW_REQUIRED_EXIT
    if state in {"failed", "needs_review", "blocked_on_precondition", "removed"}:
        return 1
    if state == "error":
        return 2
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


__all__ = ["AGENT_REVIEW_REQUIRED_EXIT", "main", "run"]


if __name__ == "__main__":  # pragma: no cover - module adapter
    raise SystemExit(main())
