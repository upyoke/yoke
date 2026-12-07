"""Remove an explicitly selected checkout mapping when installation never wrote a layer."""

from __future__ import annotations

import json
from pathlib import Path

from yoke_contracts.machine_config import schema as contract
from yoke_cli.config import github_repo_config, machine_config_file
from yoke_cli.config.machine_config_mutation import load_payload, serialized_mutation
from yoke_cli.project_install import git_boundary, owned_cleanup
from yoke_cli.project_install.files import MODE_COPY, MODE_KEY
from yoke_contracts.project_contract.install_error import ProjectInstallError


@serialized_mutation
def uninstall_registration(root: Path, *, path=None, check: bool = False) -> dict:
    """Explicit uninstall owns only the exact selected registration, never unrecorded files.

    :func:`yoke_cli.project_install.uninstall.uninstall` has already refused
    the Yoke source checkout. *check* runs every refusal and reports the same
    result without writing the machine config.
    """
    payload, cfg = load_payload(path)
    connection = owned_cleanup.registration_connection(
        payload, owned_cleanup.owning_connections(payload, root)
    )
    entries = contract.normalize_projects(
        contract.connection_project_maps(payload).get(connection)
    )
    exact = [entry for entry in entries if Path(entry["checkout"]).resolve() == root]
    if len(exact) != 1:
        raise ProjectInstallError(
            f"project_uninstall_registration_missing: {root} has no exact checkout "
            "registration or install manifest on this connection. Select the "
            "owning connection and registered checkout, then retry project uninstall."
        )
    try:
        repository = github_repo_config.is_repository(root)
    except github_repo_config.GitHubRepoConfigError as exc:
        raise ProjectInstallError(
            f"project_uninstall_git_unreadable: {root}; repair Git access or "
            "configuration, then retry project uninstall; nothing was removed."
        ) from exc
    warnings: list[str] = []
    # A tracked .yoke is the project's own content, not a lost install.
    if (
        repository
        and ((root / ".yoke").exists() or (root / ".yoke").is_symlink())
        and not git_boundary.TrackedPaths.read(root).covers(".yoke")
    ):
        raise ProjectInstallError(
            "project_uninstall_manifest_missing: .yoke exists without its install "
            "manifest. Preserve its contents and recover the install manifest, "
            "then retry project uninstall; no registration or file was removed."
        )
    reason = (
        owned_cleanup.scope_reason(root, {"project_id": exact[0]["project_id"]}, cfg)
        if repository
        else None
    )
    if reason:
        raise ProjectInstallError(
            f"project_uninstall_{reason}: checkout registration has unresolved "
            "sharing or identity. Separate shared checkouts or repair the named "
            "mapping, then retry project uninstall; nothing was removed."
        )
    group = payload["connection_projects"][connection]
    group[:] = [entry for entry in group if Path(entry["checkout"]).resolve() != root]
    if not check:
        machine_config_file.atomic_write_text(cfg, json.dumps(payload, indent=2) + "\n")
    return {
        "operation": "uninstall-check" if check else "uninstall",
        MODE_KEY: MODE_COPY,
        "repo_root": str(root),
        "outcome": "complete",
        "manifest_removed": False,
        "files_removed": [],
        "warnings": warnings,
        "local_cleanup": {
            "complete": True,
            "registration": {
                "status": "removed",
                "reason": "exact_registered_checkout",
            },
            "trust": [],
        },
    }
