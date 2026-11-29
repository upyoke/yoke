"""Rendering helpers for product-wheel ``yoke status``."""

from __future__ import annotations

import json
from typing import Any, Mapping

from yoke_cli.config import install_binding
from yoke_cli.config.machine_registration import REGISTER_RECOVERY_COMMAND
from yoke_cli.config import status_release_lineage
from yoke_contracts.machine_config import schema as contract, setup_status
from yoke_contracts.runtime_identity import human_identity_line
from yoke_contracts.machine_config.schema_transport import display_transport


#: A local install's engine and workbench answer on this machine alone.
LOCAL_REACH_LINE = (
    "  local: reachable here only — other computers cannot connect; "
    "to share it, run `yoke setup` and pick Host a server here or upyoke.com"
)


def _is_machine_local_universe(connection: Mapping[str, Any]) -> bool:
    """A Postgres connection with no remote authority is this machine's own."""
    return connection.get(
        "transport"
    ) in contract.POSTGRES_TRANSPORTS and not connection.get("authority_kind")


def render_human(report: Mapping[str, Any]) -> str:
    lines = [
        "Yoke status",
        f"  ok: {str(report.get('ok')).lower()}",
        f"  config: {report.get('config_path')}",
        setup_status.folder_line(report),
    ]
    install = report.get("install")
    if isinstance(install, Mapping):
        lines.append(f"  install: {install_binding.label(install)}")
    identity_line = human_identity_line(report)
    if identity_line:
        lines.append(identity_line)
    lineage_label = status_release_lineage.label(report.get("release_lineage"))
    if lineage_label:
        lines.append(f"  release: {lineage_label}")
    server = report.get("server") or {}
    if isinstance(server, Mapping) and server.get("relevant"):
        if server.get("reachable") is True:
            engine = server.get("engine_version") or "<not advertised>"
            authority = server.get("authority") or "<unknown>"
            actor = server.get("actor") or {}
            actor_label = (
                actor.get("label") or actor.get("id") or "<unverified>"
                if isinstance(actor, Mapping)
                else "<unverified>"
            )
            identity = (
                str(actor_label)
                if server.get("identity_verified") is True
                else "<unverified>"
            )
            lines.append(
                f"  server: engine={engine} authority={authority} identity={identity}"
            )
        elif server.get("reachable") is False:
            lines.append("  server: unreachable (engine version unknown)")
        else:
            lines.append("  server: not probed")
    connection = report.get("connection") or {}
    if isinstance(connection, Mapping):
        protected_label = str(connection.get(contract.PROTECTED_FLAG_KEY) is True).lower()
        lines.append(
            "  connection: "
            f"env={connection.get('env') or '<missing>'} "
            f"transport={display_transport(connection) or '<missing>'} "
            f"protected={protected_label} "
            f"credential={connection.get('credential_source', {}).get('kind') or '<missing>'} "
            f"envs={','.join(connection.get('envs') or []) or '<none>'}"
        )
        if _is_machine_local_universe(connection):
            lines.append(LOCAL_REACH_LINE)
    project = report.get("project") or {}
    if isinstance(project, Mapping) and project.get("hooks_disabled_by"):
        lines.append(f"  hooks: disabled by {project['hooks_disabled_by']}")
    if isinstance(project, Mapping):
        if project.get("project_id"):
            lines.append(
                "  project: "
                f"id={project.get('project_id')} "
                f"scope={project.get('board_scope') or '<missing>'} "
                f"board={project.get('board_render_path') or '<missing>'}"
            )
        else:
            lines.append("  project: no project here")
    runtime = report.get("runtime") or {}
    if isinstance(runtime, Mapping):
        lines.append(
            "  runtime: "
            f"python={runtime.get('python_version')} "
            f"yoke={runtime.get('yoke_executable') or '<not on PATH>'}"
        )
        user_path = runtime.get("user_path")
        if isinstance(user_path, Mapping):
            lines.append(
                f"  Windows user PATH ({user_path['location']}): "
                + str(user_path.get("error") or user_path.get("value") or "<empty>")
            )
            if not user_path.get("contains_tool_bin"):
                lines.append(
                    "  PATH recovery: run yoke path doctor, then yoke path fix --yes and open a new terminal."
                )
    db = report.get("db") or {}
    if isinstance(db, Mapping):
        lines.append(
            "  db: "
            f"relevant={db.get('relevant')} "
            f"ok={db.get('ok')} "
            f"action={db.get('action') or '<none>'}"
        )
    from yoke_cli.config.status_repository import describe

    if line := describe(dict(report.get("repository") or {})):
        lines.append(line)
    doctor = report.get("doctor")
    if isinstance(doctor, Mapping) and doctor.get("summary"):
        lines.append(f"  doctor: {doctor.get('summary')}")
    relay = report.get("relay")
    if isinstance(relay, Mapping) and relay.get("relevant"):
        lines.append(
            f"  relay: env={relay.get('environment')} ok={relay.get('ok')} "
            f"running={relay.get('running')} heartbeat_current={relay.get('heartbeat_current')}"
            + (f" ({relay['reason']})" if relay.get("reason") else "")
        )
    issues = list(report.get("issues") or [])
    if issues:
        lines.append("  issues:")
        for issue in issues:
            hint = f" Hint: {issue['hint']}" if issue.get("hint") else ""
            lines.append(
                f"    - [{issue['severity']}] {issue['code']}: {issue['message']}{hint}"
            )
    else:
        lines.append("  issues: none")
    machine = report.get("machine") or {}
    if isinstance(machine, Mapping) and machine.get("machine_id"):
        if machine.get("registered"):
            lines.append(
                f"  machine: {machine.get('name')} "
                f"({machine.get('machine_id')}) registered"
            )
        else:
            lines.append(
                f"  machine: {machine.get('machine_id')} not registered "
                f"({machine.get('reason')}); "
                f"register with `{REGISTER_RECOVERY_COMMAND}`"
            )
    policies = report.get("surface_policies") or {}
    marks = policies.get("marks") if isinstance(policies, Mapping) else None
    if isinstance(marks, list) and marks:
        lines.append("  surface marks:")
        for mark in marks:
            if not isinstance(mark, Mapping):
                continue
            lines.append(
                f"    - {mark.get('surface')} disabled "
                f"({mark.get('reason')}) "
                f"enable: yoke session-control surface-policy enable "
                f"--machine {mark.get('machine_id')} "
                f"--surface {mark.get('surface')}"
            )
    session = report.get("session")
    if isinstance(session, Mapping):
        lines.append("  session state:")
        for key in ("presence", "activity", "intent", "holds", "custody", "error"):
            if key in session:
                lines.append(f"    {key}: {session[key]}")
    if report.get("item_state"):
        item = {
            key: value
            for key, value in report["item_state"].items()
            if key != "next_actor"
        }
        lines.append(f"  item state: {item}")
    return "\n".join(lines) + "\n"


def dumps_json(report: Mapping[str, Any]) -> str:
    return json.dumps(report, indent=2, sort_keys=True) + "\n"


__all__ = ["dumps_json", "render_human"]
