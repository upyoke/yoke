"""Product-wheel ``yoke status``: config, mapping, credentials, import surface."""

from __future__ import annotations

import importlib.util
import os
from importlib.metadata import PackageNotFoundError, version as metadata_version
from pathlib import Path
from typing import Any, Mapping

from yoke_cli.config import install_binding, status_release_lineage, status_server
from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.config.status_credentials import credential_status as _credential_status
from yoke_cli.config.status_environment import ambient_env_status, permission_issues
from yoke_cli.config.status_render import dumps_json, render_human
from yoke_cli.config.status_project import _project_status
from yoke_cli.config.status_runtime import (
    build_runtime_status,
    with_runtime_identity,
)
from yoke_cli.config.status_doctor import attach_doctor
from yoke_cli.config.status_machine_registry import attach_machine_registry
from yoke_cli.config.status_relay import attach_relay
from yoke_cli.config.status_surface_policy import attach_live_marks
from yoke_contracts.engine_version import ENGINE_DISTRIBUTION_NAME
from yoke_contracts.install_binding import distribution_version_for_module
from yoke_contracts.owner_private_path import is_owner_private_file
from yoke_contracts.machine_config import schema as contract, setup_status

REQUIRED_IMPORTS = (
    "yoke_cli",
    "yoke_contracts",
    "yoke_harness",
    "pydantic",
    "pyfiglet",
)
PRODUCT_RUNTIME_MODULES = {
    install_binding.CLI_DISTRIBUTION_NAME: "yoke_cli",
    "yoke-contracts": "yoke_contracts",
    "yoke-harness": "yoke_harness",
    ENGINE_DISTRIBUTION_NAME: "yoke_core",
}
PRODUCT_RUNTIME_PACKAGES = tuple(PRODUCT_RUNTIME_MODULES)


def build_status(
    *,
    config_path: str | Path | None = None,
    repo_root: str | Path | None = None,
    explicit_env: str | None = None,
    check_reachability: bool = True,
) -> dict[str, Any]:
    selected_path = machine_config.config_path(config_path)
    selected_repo = Path(repo_root).expanduser() if repo_root else Path.cwd()
    from yoke_contracts.windows_preflight_facts import collect_facts
    from yoke_contracts.windows_preflight import verdicts

    native_facts = collect_facts(home=selected_path.parent, repo=selected_repo)
    issues: list[dict[str, str]] = verdicts(native_facts)
    try:
        payload = machine_config.load_config(selected_path)
    except machine_config.MachineConfigError as exc:
        return _report(
            False,
            selected_path,
            selected_repo,
            issues
            + [
                _issue(
                    "error",
                    "config_json",
                    str(exc),
                    "Fix JSON syntax or regenerate from `yoke config example`.",
                )
            ],
        )
    # An unset-up machine owes one answer, `yoke setup`: it writes the
    # connections, env, paths and project mapping the skipped checks would flag.
    # The installer's own config file (machine id, distribution) is not setup.
    set_up = setup_status.is_set_up(payload)
    if not set_up:
        preflight = setup_status.setup_blocking(issues)
        issues = [setup_status.not_set_up_issue(selected_path), *preflight]
    else:
        issues.extend(
            issue.as_dict()
            for issue in contract.validate_payload(payload, explicit_env=explicit_env)
        )
        issues.extend(permission_issues(selected_path))
    normalized = contract.normalize_payload(payload)
    connection, connection_issues = _connection_status(
        normalized,
        config_path=selected_path,
        explicit_env=explicit_env,
    )
    if set_up:
        issues.extend(connection_issues)
    temp = _path_status(machine_config.temp_root(selected_path), "temp_root")
    cache = _path_status(machine_config.cache_dir(selected_path), "cache_dir")
    path_issues = temp.pop("issues") + cache.pop("issues")
    if set_up:
        issues.extend(path_issues)
    from yoke_contracts.hook_runner.folder_scope import disabled_folder

    project = _project_status(selected_repo, selected_path)
    project["hooks_disabled_by"] = disabled_folder(selected_repo, payload)
    project_issues = project.pop("issues")
    if set_up:
        issues.extend(project_issues)
    runtime = _runtime_status(connection)
    issues.extend(runtime.pop("issues"))
    db = _db_status(connection, runtime=runtime, check_reachability=check_reachability)
    issues.extend(db.pop("issues"))
    server = status_server.server_status(
        connection,
        config_path=selected_path,
        explicit_env=explicit_env,
        check_reachability=check_reachability,
    )
    issues.extend(server.pop("issues"))
    from yoke_cli.config.status_repository import repository_status

    repository = repository_status(selected_repo, check_reachability=check_reachability)
    if set_up:
        issues.extend(repository.pop("issues"))
    env = ambient_env_status()
    ok = not any(issue["severity"] == "error" for issue in issues)
    owner_only = is_owner_private_file(selected_path)
    report = _report(ok, selected_path, selected_repo, issues)
    report.update(
        {
            "config": {
                "path": str(selected_path),
                "exists": selected_path.is_file(),
                "owner_only": bool(owner_only),
            },
            "connection": connection,
            "paths": {"temp_root": temp, "cache_dir": cache},
            "project": project,
            "runtime": runtime,
            "db": db,
            "server": server,
            "repository": {k: v for k, v in repository.items() if k != "issues"},
            "ambient_env": env,
            "native_preflight": native_facts,
        }
    )
    report = attach_machine_registry(
        attach_live_marks(with_runtime_identity(report), selected_path),
        selected_path,
    )
    if set_up:
        report = attach_relay(report, selected_path, explicit_env=explicit_env)
    return attach_doctor(report)


def _connection_status(
    payload: Mapping[str, Any],
    *,
    config_path: Path,
    explicit_env: str | None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    issues: list[dict[str, str]] = []
    raw_connections = payload.get("connections")
    available = (
        sorted(map(str, raw_connections))
        if isinstance(raw_connections, Mapping)
        else []
    )
    connection: Mapping[str, Any] = {}
    try:
        connection = contract.active_connection(payload, explicit_env=explicit_env)
    except contract.MachineConfigContractError as exc:
        issues.append(_issue("error", "active_env", str(exc)))
    source = connection.get("credential_source")
    source = source if isinstance(source, Mapping) else {}
    credential = _credential_status(source, config_path=config_path)
    issues.extend(credential.pop("issues"))
    authority = connection.get("authority")
    transport = str(connection.get("transport") or "")
    status = {
        "env": str(connection.get("env") or ""),
        "envs": available,
        "transport": transport,
        "protected": contract.connection_is_protected(connection),
        "api_url": connection.get("api_url") or "",
        "authority_kind": (
            str(authority.get("kind") or "") if isinstance(authority, Mapping) else ""
        ),
        "credential_source": credential,
        "client_authority": (
            "local-core" if transport in contract.POSTGRES_TRANSPORTS else "api"
        ),
    }
    return status, issues


def _runtime_status(connection: Mapping[str, Any]) -> dict[str, Any]:
    return build_runtime_status(
        connection,
        required_imports=REQUIRED_IMPORTS,
        runtime_packages=PRODUCT_RUNTIME_PACKAGES,
        import_status=_import_status,
        package_version=_package_version,
        issue=_issue,
    )


def _package_version(name: str, *, source_bound: bool) -> str:
    # Source-bound CLI: blank versions so checkout code is not mixed with wheels.
    if source_bound:
        return ""
    # HTTPS product commands must not import the engine; use distribution metadata.
    if name == ENGINE_DISTRIBUTION_NAME:
        try:
            return metadata_version(name)
        except PackageNotFoundError:
            return ""
    module_name = PRODUCT_RUNTIME_MODULES.get(name)
    if not module_name:
        return ""
    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError):
        return ""
    return distribution_version_for_module(
        name,
        spec.origin if spec else None,
    )


def _db_status(
    connection: Mapping[str, Any],
    *,
    runtime: Mapping[str, Any],
    check_reachability: bool,
) -> dict[str, Any]:
    relevant = connection.get("transport") in contract.POSTGRES_TRANSPORTS
    if not relevant:
        return {"relevant": False, "ok": None, "action": "", "issues": []}
    imports = runtime.get("imports")
    imports = imports if isinstance(imports, Mapping) else {}
    core_available = _import_available(imports, "yoke_core")
    psycopg_available = _import_available(imports, "psycopg")
    if not core_available:
        return {
            "relevant": True,
            "ok": False,
            "action": "local_postgres_core_unavailable",
            "issues": [],
        }
    if not psycopg_available:
        return {
            "relevant": True,
            "ok": False,
            "action": "local_postgres_driver_unavailable",
            "issues": [],
        }
    if not check_reachability:
        return {"relevant": True, "ok": None, "action": "skipped", "issues": []}
    return {
        "relevant": True,
        "ok": True,
        "action": "local_postgres_admin_env",
        "issues": [],
    }


def _path_status(raw: str | Path, label: str) -> dict[str, Any]:
    path = Path(raw).expanduser()
    exists = path.exists()
    parent = path if exists else path.parent
    writable = os.access(path if exists else parent, os.W_OK)
    issues = (
        []
        if writable
        else [
            _issue(
                "error",
                f"{label}_not_writable",
                f"{label} is not writable: {path}",
                "Choose a writable path in ~/.yoke/config.json.",
            )
        ]
    )
    return {
        "path": str(path),
        "exists": exists,
        "writable": writable,
        "issues": issues,
    }


def _import_status(name: str) -> dict[str, Any]:
    try:
        spec = importlib.util.find_spec(name)
    except ImportError as exc:
        return {"available": False, "origin": "", "error": str(exc)}
    return {
        "available": spec is not None,
        "origin": spec.origin if spec and spec.origin else "",
    }


def _import_available(imports: Mapping[str, Any], name: str) -> bool:
    item = imports.get(name)
    return bool(item.get("available")) if isinstance(item, Mapping) else False


def _issue(severity: str, code: str, message: str, hint: str = "") -> dict[str, str]:
    item = {"severity": severity, "code": code, "message": message}
    if hint:
        item["hint"] = hint
    return item


def _report(
    ok: bool,
    config_path: Path,
    repo_root: Path,
    issues: list[dict[str, str]],
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "ok": ok,
        "config_path": str(config_path),
        "repo_root": str(repo_root),
        "repo_is_git_checkout": setup_status.is_git_checkout(repo_root),
        "install": install_binding.detect(),
        "issues": issues,
    }
    lineage = status_release_lineage.detect(repo_root)
    if lineage is not None:
        report["release_lineage"] = lineage
    return report


__all__ = ["build_status", "dumps_json", "render_human"]
