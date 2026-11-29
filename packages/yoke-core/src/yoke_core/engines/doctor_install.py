"""Install readiness roster and machine-local observations."""

from __future__ import annotations

import json
import os
import shlex
import urllib.request
from contextlib import nullcontext

from yoke_contracts.engine_version import ENGINE_VERSION_HEADER, local_handshake_version
from yoke_contracts.execution_provenance import collect_execution_provenance
from yoke_contracts.harness_cli_manifest import HARNESS_CLI_MANIFESTS
from yoke_contracts.owner_private_path import keep_owner_private
from yoke_contracts.machine_config.schema import (
    TRANSPORT_HTTPS,
    MachineConfigContractError,
)
from yoke_contracts.machine_config.served_view_connection import server_workbench_url
from yoke_contracts.runtime_identity import SERVED_BUILD_PATH
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.runtime_ports.universe_ui_daemon_state import get_universe_ui_daemon_state
from yoke_contracts.path_harness_clis import resolve_harness_clis
from yoke_contracts.runtime_ports.dispatcher import get_dispatcher
from yoke_core.domain.control_plane_transport import ControlPlaneRefused, relay
from yoke_core.domain.project_scratch_dir import scratch_project
from yoke_core.domain.session_orientation_delivery import orientation_delivered
from yoke_core.engines.doctor_applicability import NOT_APPLICABLE
from yoke_core.engines.doctor_registry_types import HealthCheck
from yoke_core.engines.doctor_report import DoctorArgs, RecordCollector, _run

# Guidance checks are kept with their filesystem evidence owner.
from yoke_core.engines.doctor_install_guidance import (
    hc_install_residue,
    hc_installed_guidance,
    hc_instruction_discovery,
)


from yoke_core.engines.doctor_hc_connections import (
    active_connection_failure as active_connection_failure,
    hc_connections,
)


build_actor = get_dispatcher().build_actor


INSTALL_SLUGS = (
    "connections",
    "machine-registry",
    "session-relay",
    "hook-resident",
    "harness-unattended-posture",
    "harness-setup",
    "project-gh-auth",
    "harness-cli-auth",
    "dashboard-current-build",
    "session-hook-registration",
    "install-residue",
    "installed-guidance",
    "instruction-discovery",
)


SESSION_REQUIRED_DETAIL = (
    "session_required: no agent session is active. Start a harness "
    "session and run `yoke doctor run --session` to verify readiness."
)


# In-session `claude auth status` takes ~5.2s on WSL2 (QA run 71550); three
# harness probes at this bound still fit doctor's 45s check budget.
HARNESS_AUTH_PROBE_TIMEOUT_S = 12


def harness_auth(manifest, executable: str) -> tuple[bool, str]:
    """Whether one harness CLI is signed in, and the line that says so.

    Signed out is the CLI's own answer; a probe that timed out, failed or
    printed nothing readable is a probe failure and earns no re-login advice.
    Native auth output holds private account data, so it is never echoed.
    """
    command = f"`{shlex.join((manifest.executable, *manifest.auth_args))}`"
    try:
        with keep_owner_private(manifest.private_config_paths()):
            probe = _run([executable, *manifest.auth_args], timeout=HARNESS_AUTH_PROBE_TIMEOUT_S)
    except OSError as exc:
        return False, f"HARNESS_PRIVATE_CONFIG_EXPOSED: {command} {exc}"
    code = probe.returncode
    signed_out = (
        f"HARNESS_SIGNED_OUT: {manifest.executable} is not signed in. "
        f"{manifest.sign_in_recovery(executable)}"
    )
    if code == 124:
        return False, _probe_failed(command, f"timed out after {HARNESS_AUTH_PROBE_TIMEOUT_S}s")
    if not manifest.auth_signed_in_key:
        # Without a status document the exit code is the CLI's answer.
        if code == 0:
            return True, f"{manifest.executable} is signed in."
        return False, f"{signed_out} ({command} exited {code})"
    # A signed-out CLI may exit non-zero while still printing its document.
    try:
        document = json.loads(probe.stdout)
        signed_in = document.get(manifest.auth_signed_in_key) is True
    except (ValueError, TypeError, AttributeError):
        return False, _probe_failed(command, f"exited {code} without a JSON status document")
    if not signed_in:
        return False, signed_out
    if code != 0:
        return False, _probe_failed(command, f"exited {code}")
    return True, f"{manifest.executable} is signed in."


def _probe_failed(command: str, outcome: str) -> str:
    # Neither stream is echoed: both can carry private account data.
    return f"HARNESS_AUTH_PROBE_FAILED: {command} {outcome}."


def installed_harness_clis() -> dict[str, str]:
    """Harness id -> CLI path from the shared PATH and bundled-executable resolver."""
    return {
        entry.harness_id: entry.path
        for entry in resolve_harness_clis(os.environ.get("PATH"))
        if entry.path
    }


def hc_harness_cli_auth(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    available = installed_harness_clis()
    for manifest in HARNESS_CLI_MANIFESTS:
        executable = available.get(manifest.harness_id)
        if executable is None:
            continue
        signed_in, detail = harness_auth(manifest, executable)
        rec.record(
            "harness-cli-auth",
            "Harness CLI sign-in",
            "PASS" if signed_in else "WARN",
            detail,
        )
    if not available:
        rec.record(
            "harness-cli-auth",
            "Harness CLI sign-in",
            "WARN",
            "HARNESS_CLI_MISSING: no supported harness CLI was found. "
            + " ".join(m.missing_cli_recovery() for m in HARNESS_CLI_MANIFESTS),
        )


class _DashboardNotRunning(ValueError):
    """No machine-local dashboard process is running."""


def dashboard_identity() -> tuple[str, str]:
    record = get_universe_ui_daemon_state().read_record()
    if record is None or not get_universe_ui_daemon_state().process_alive(record.pid):
        raise _DashboardNotRunning("DASHBOARD_NOT_RUNNING")
    host = "127.0.0.1" if record.host in {"0.0.0.0", "::"} else record.host
    if ":" in host:
        host = f"[{host}]"
    with urllib.request.urlopen(
        f"http://{host}:{record.port}{SERVED_BUILD_PATH}", timeout=3
    ) as response:
        return response.read(256).decode("utf-8").strip(), response.headers.get(
            ENGINE_VERSION_HEADER, ""
        )


def active_https_connection():
    """The active connection when it relays over https, else ``None``."""
    try:
        connection = machine_config.active_connection()
    except MachineConfigContractError:
        return None
    if str(connection.get("transport") or "").strip() != TRANSPORT_HTTPS:
        return None
    return connection


def hc_dashboard_current_build(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    hosted = active_https_connection()
    if hosted is not None:
        rec.record(
            "dashboard-current-build",
            "Dashboard runs the installed build",
            "N/A",
            f"The active connection {hosted.get('env')!r} is https: its server "
            "serves the workbench, so no local dashboard runs here. Open "
            f"{server_workbench_url(hosted)} in a browser.",
        )
        return
    try:
        build, version = dashboard_identity()
        expected = collect_execution_provenance()["source_sha"]
        installed = local_handshake_version()
        if expected != "unknown":
            current = bool(expected) and build == expected
        else:
            current = bool(installed and installed != "0.1.0") and version == installed
        if not current:
            raise ValueError("DASHBOARD_BUILD_UNVERIFIED")
    except _DashboardNotRunning:
        rec.record(
            "dashboard-current-build",
            "Dashboard runs the installed build",
            "N/A",
            "DASHBOARD_NOT_RUNNING: no local dashboard is running, so none can "
            "be stale. Run `yoke ui up` to open it.",
        )
        return
    except (OSError, ValueError, UnicodeError):
        rec.record(
            "dashboard-current-build",
            "Dashboard runs the installed build",
            "FAIL",
            "DASHBOARD_BUILD_UNVERIFIED: the running dashboard is stale, unreachable, or has no matching build identity. Run `yoke ui down`, then `yoke ui up`.",
        )
        return
    rec.record(
        "dashboard-current-build",
        "Dashboard runs the installed build",
        "PASS",
        "The running dashboard matches the installed code identity.",
    )


class _SessionHookUnproven(ValueError):
    """A registered session or its orientation could not be proven."""


def session_hook_recovery(reason: str = "SESSION_HOOK_UNOBSERVED") -> str:
    """The unproven-registration line: what happened and the one next step."""
    return (
        f"{reason}: registration and hook delivery for this "
        "session are not both proven. Start a new harness session in the "
        "installed project (quit and reopen the harness app if it stays open), "
        "then rerun the same `yoke doctor run` command."
    )


def hc_session_hook_registration(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    from yoke_contracts.hook_runner.folder_scope import folder_scope

    scope = folder_scope()
    if scope != "registered":
        rec.record(
            "session-hook-registration", "This session received a registering hook",
            NOT_APPLICABLE, f"Folder is {scope}; hooks create no server session here.",
        )
        return
    try:
        session_id = build_actor().session_id
        if not session_id and (not args.only or args.only == ",".join(INSTALL_SLUGS)):
            rec.record(
                "session-hook-registration",
                "This session received a registering hook",
                NOT_APPLICABLE,
                SESSION_REQUIRED_DETAIL,
            )
            return
        if not session_id:
            raise _SessionHookUnproven("SESSION_HOOK_UNOBSERVED")
        identity = relay("sessions.identity", {})
        if identity.get("session_id") != session_id:
            raise _SessionHookUnproven("SESSION_REGISTRATION_UNVERIFIED")
        if args.project:
            try:
                expected_project = relay(
                    "projects.get", {"project": str(args.project), "field": "id"}
                ).get("value")
            except ControlPlaneRefused as exc:
                if exc.code != "not_found":
                    raise
                rec.record(
                    "session-hook-registration",
                    "This session received a registering hook",
                    "FAIL",
                    f"project_not_found: {str(args.project)!r} is not a project "
                    "slug or id. Run `yoke projects list`, then rerun with an "
                    "existing `--project`.",
                )
                return
            if str(identity.get("project_id")) != str(expected_project):
                raise _SessionHookUnproven("SESSION_HOOK_PROJECT_MISMATCH")
        project_id = identity.get("project_id")
        # Outside-project hooks use the authority's machine scratch namespace.
        with scratch_project(str(project_id)) if project_id else nullcontext():
            if not orientation_delivered(session_id):
                raise _SessionHookUnproven("SESSION_HOOK_UNOBSERVED")
    except _SessionHookUnproven as exc:
        rec.record(
            "session-hook-registration",
            "This session received a registering hook",
            "FAIL",
            session_hook_recovery(str(exc)),
        )
        return
    except (OSError, RuntimeError, ValueError, LookupError) as exc:
        rec.record(
            "session-hook-registration",
            "This session received a registering hook",
            "FAIL",
            f"SESSION_HOOK_CHECK_FAILED: {exc}. Resolve the reported failure, "
            "then rerun the same `yoke doctor run` command.",
        )
        return
    rec.record(
        "session-hook-registration",
        "This session received a registering hook",
        "PASS",
        "The control plane registered this session and its local hook confirmed orientation delivery.",
    )


INSTALL_HEALTH_CHECKS = [
    HealthCheck(
        "connections", "Connection credentials and operating actors", hc_connections
    ),
    HealthCheck("harness-cli-auth", "Harness CLI sign-in", hc_harness_cli_auth),
    HealthCheck(
        "dashboard-current-build",
        "Dashboard runs the installed build",
        hc_dashboard_current_build,
    ),
    HealthCheck(
        "session-hook-registration",
        "This session received a registering hook",
        hc_session_hook_registration,
    ),
    HealthCheck(
        "install-residue", "No configuration from another install", hc_install_residue
    ),
    HealthCheck(
        "installed-guidance",
        "Installed guidance matches the running code",
        hc_installed_guidance,
    ),
    HealthCheck(
        "instruction-discovery",
        "Canonical instructions are reachable",
        hc_instruction_discovery,
    ),
]
