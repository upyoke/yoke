"""``yoke doctor run`` and ``yoke doctor last-run get`` flag adapters.

``yoke doctor run`` is the Doctor surface for every transport and the
command ``yoke watch doctor`` wraps. Exactly one scope flag (``--install`` | ``--session``
| ``--quick`` | ``--full`` | ``--only NAMES``) is required; the explicit-scope rule
mirrors the engine entrypoint and is enforced server-side. Outside every
project only the machine-scope checks run, and each project-scope check is
named as not applicable (``doctor_machine_scope``).

Both transports stream the same per-check progress lines while they
work. A relayed run learns each verdict as its bounded batch returns and
renders the line from that row; a local-Postgres run dispatches in this
same process, so it installs the sink and the handler's own check loop
writes the lines directly. ``doctor.last_run.get`` serves the most
recent completed run recorded in ``doctor_runs`` without re-running any
checks.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, List

from yoke_contracts.deployment_destination import (
    DESTINATION_HOSTED,
    DESTINATION_LOCAL,
    DESTINATION_SERVER,
)
from yoke_contracts.project_defaults import MissingProjectError
from yoke_cli.config.project_selection import required_project_context

from yoke_contracts.onboard_destinations import is_hosted_url

from yoke_cli.commands._helpers import (
    add_json_arg,
    add_session_arg,
    build_actor,
    dispatch_and_emit,
    ensure_handlers_loaded,
    parse_or_usage_error,
)
from yoke_cli.commands.adapters.doctor_install import connection_failure
from yoke_cli.commands.adapters.doctor_output import (
    emit_doctor_response,
    stream_progress_to_stderr,
)
from yoke_cli.transport.dispatcher import call_dispatcher
from yoke_cli.transport import https as https_transport
from yoke_cli.transport.https import TransportError
from yoke_contracts.api.function_call import FunctionCallResponse, FunctionError, TargetRef
from yoke_contracts.doctor_budget import CHUNK_BUDGET_S


__all__ = [
    "doctor_run",
    "DOCTOR_RUN_USAGE",
    "doctor_last_run_get",
    "DOCTOR_LAST_RUN_GET_USAGE",
]

DOCTOR_RUN_READ_TIMEOUT_S = CHUNK_BUDGET_S
DOCTOR_CHUNK_MAX_CHECKS = 1

DOCTOR_RUN_USAGE = (
    "yoke doctor run (--install | --session | --quick | --full | --only NAMES) [--fix] "
    "[--project NAME] [--file PATH] [--db-path PATH] [--session-id S] [--json]"
)

DOCTOR_LAST_RUN_GET_USAGE = (
    "yoke doctor last-run get [--project NAME] [--full] [--session-id S] [--json]"
)


def doctor_last_run_get(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke doctor last-run get",
        usage=DOCTOR_LAST_RUN_GET_USAGE,
    )
    parser.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help=(
            "Project slug or id whose last run to show (default: the "
            "checkout's mapped project)."
        ),
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, DOCTOR_LAST_RUN_GET_USAGE)
    if parsed is None:
        return 2
    try:
        project = required_project_context(parsed.project)
    except MissingProjectError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    payload: Dict[str, Any] = {"project": project}
    return dispatch_and_emit(
        function_id="doctor.last_run.get",
        target=TargetRef(kind="global"),
        payload=payload,
        session_id=parsed.session_id,
        json_mode=parsed.json_mode,
    )


def doctor_run(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke doctor run",
        usage=DOCTOR_RUN_USAGE,
    )
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--install",
        action="store_true",
        help=(
            "Install readiness: machine, harness, dashboard and instruction discovery. "
            "Outside an agent session, session hook registration is N/A; "
            "use --session inside a harness to verify it."
        ),
    )
    scope.add_argument(
        "--session",
        action="store_true",
        help=(
            "Session readiness: this session is registered, and its own harness "
            "CLI is signed in and runs yoke without approval prompts."
        ),
    )
    scope.add_argument(
        "--quick", action="store_true", help="Run a sample of the critical health checks."
    )
    scope.add_argument(
        "--full", action="store_true", help="Run every registered health check."
    )
    scope.add_argument(
        "--only", default=None, metavar="NAMES",
        help="Run only these health checks, as comma-separated slugs.",
    )
    parser.add_argument(
        "--fix", action="store_true", help="Apply auto-fixes where supported."
    )
    parser.add_argument(
        "--project",
        default=None,
        metavar="NAME",
        help=(
            "Project to run against. Defaults to the project bound to the "
            "checkout you are standing in."
        ),
    )
    parser.add_argument(
        "--file",
        default=None,
        metavar="PATH",
        help="Also write the rendered health report to PATH (human mode).",
    )
    parser.add_argument(
        "--db-path", dest="db_path", default=None, metavar="PATH",
        help="Use this database file instead of the default.",
    )
    add_session_arg(parser)
    add_json_arg(parser)
    parsed = parse_or_usage_error(parser, args, DOCTOR_RUN_USAGE)
    if parsed is None:
        return 2
    failure = _active_codex_posture_failure(parsed) or connection_failure()
    if failure is not None:
        return emit_doctor_response(
            failure, json_mode=parsed.json_mode, report_file=parsed.file
        )
    only = _requested_only(parsed)
    try:
        project = required_project_context(parsed.project)
    except MissingProjectError as exc:
        return _run_without_project(parsed, only, str(exc))
    payload: Dict[str, Any] = {
        "project": project,
        "quick": bool(parsed.quick),
        "full": bool(parsed.full),
        "fix": bool(parsed.fix),
        "runtime": _runtime_for_active_connection(),
    }
    if only:
        payload["only"] = only
    if parsed.db_path:
        payload["db_path"] = parsed.db_path
    # One sink for the whole run, whichever transport serves it: every
    # check this process executes emits through the shared executor, and
    # a relayed batch's verdicts are rendered from its rows as they land.
    with stream_progress_to_stderr():
        if _active_transport_is_https():
            from yoke_cli.commands.adapters.doctor_https_compose import (
                resolve_operator_project,
            )

            payload["project"] = resolve_operator_project(str(payload["project"]))
            return _dispatch_chunked(
                payload=payload,
                session_id=parsed.session_id,
                json_mode=parsed.json_mode,
                report_file=parsed.file,
            )
        return _dispatch_in_process(
            payload=payload,
            session_id=parsed.session_id,
            json_mode=parsed.json_mode,
            report_file=parsed.file,
        )


def _active_codex_posture_failure(
    parsed: argparse.Namespace,
) -> FunctionCallResponse | None:
    # The named repair must remain reachable when saved defaults need fixing.
    if parsed.fix and parsed.only == "harness-setup":
        return None
    from yoke_harness.codex_session_posture import (
        ambient_codex_session_id,
        codex_session_posture,
    )
    from yoke_harness.hooks.identity_codex_runtime import _codex_resolve_entrypoint

    session_id = ambient_codex_session_id()
    if not session_id or _codex_resolve_entrypoint(session_id) == "codex-vscode":
        return None
    command = "yoke doctor run --session" if parsed.session else None
    code, detail = codex_session_posture(session_id, command=command)
    # The ordinary session check owns missing or unverifiable evidence.
    if code != "HARNESS_POSTURE_RESTRICTED":
        return None
    return FunctionCallResponse(
        success=False, function="doctor.run.run", version="v1", request_id="",
        error=FunctionError(code=code, message=detail),
    )


def _requested_only(parsed: argparse.Namespace) -> str | None:
    """The explicit roster a scope flag names, or ``None`` for quick/full."""
    if parsed.install:
        from yoke_cli.commands.adapters.doctor_install import install_slugs

        return ",".join(install_slugs())
    if parsed.session:
        from yoke_cli.commands.adapters.doctor_install import session_slugs

        return ",".join(session_slugs())
    return parsed.only or None


def _run_without_project(
    parsed: argparse.Namespace, only: str | None, refusal: str
) -> int:
    """Run the machine-scope checks a project-less caller asked for."""
    from yoke_cli.commands.adapters.doctor_machine_scope import (
        requested_slugs,
        run_without_project,
    )

    with stream_progress_to_stderr():
        response, refused = run_without_project(
            slugs=requested_slugs(only) if only else None,
            quick=bool(parsed.quick),
            fix=bool(parsed.fix),
            refusal=refusal,
        )
    if response is None:
        print(refused, file=sys.stderr)
        return 2
    return emit_doctor_response(
        response, json_mode=parsed.json_mode, report_file=parsed.file
    )


def _dispatch_in_process(
    *,
    payload: Dict[str, Any],
    session_id: str | None,
    json_mode: bool,
    report_file: str | None,
) -> int:
    """Run the checks in this process, one dispatch for the whole roster.

    A non-https connection dispatches in-process, so the handler's check
    loop runs under the caller's progress sink and streams each verdict
    without the client having to chunk the roster to see one.
    """
    ensure_handlers_loaded()
    response = call_dispatcher(
        function_id="doctor.run.run",
        target=TargetRef(kind="global"),
        payload=payload,
        actor=build_actor(session_id=session_id),
        timeout_s=DOCTOR_RUN_READ_TIMEOUT_S,
    )
    return emit_doctor_response(response, json_mode=json_mode, report_file=report_file)


def _active_transport_is_https() -> bool:
    try:
        return https_transport.resolve_https_connection() is not None
    except TransportError:
        return False


def _runtime_for_active_connection() -> str:
    """Which deployment destination will execute the checks.

    The client knows this and the control plane does not: an HTTPS relay
    runs the checks wherever the connection points, while a local-Postgres
    connection dispatches them in-process on this machine. Sending it means
    the runner never has to guess whether it can see a source tree.
    """
    try:
        connection = https_transport.resolve_https_connection()
    except TransportError:
        return DESTINATION_LOCAL
    if connection is None:
        return DESTINATION_LOCAL
    return (
        DESTINATION_HOSTED
        if is_hosted_url(getattr(connection, "api_url", ""))
        else DESTINATION_SERVER
    )


def _dispatch_chunked(
    *,
    payload: Dict[str, Any],
    session_id: str | None,
    json_mode: bool,
    report_file: str | None,
) -> int:
    from yoke_cli.commands.adapters.doctor_https_run import dispatch_chunked

    return dispatch_chunked(
        payload=payload,
        session_id=session_id,
        json_mode=json_mode,
        chunk_max_checks=DOCTOR_CHUNK_MAX_CHECKS,
        timeout_s=DOCTOR_RUN_READ_TIMEOUT_S,
        report_file=report_file,
    )
