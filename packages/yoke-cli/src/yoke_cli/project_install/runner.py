"""Install, refresh, and uninstall the product operating layer.

External checkouts receive untracked copy output beside the project's own
tracked content, which no run edits. Source checkout wiring belongs to
``yoke dev setup``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from yoke_contracts.machine_config.checkout import main_checkout

from yoke_cli.project_repository_identity import assert_install_repository
from yoke_cli.config import github_project_setup
from yoke_contracts.machine_config import reader as machine_config
from yoke_cli.config import writer as machine_config_writer
from yoke_cli.commands.adapters.project_snapshot import (
    sync_local_snapshot_for_write,
)
from yoke_cli.project_install import files as files_layer
from yoke_cli.project_install import checkout_gate
from yoke_cli.project_install import git_boundary
from yoke_cli.project_install import owned_cleanup
from yoke_cli.project_install import repository_layer

# Re-exported: ``project_install`` and the source-dev refresh path both reach
# the bundle write through this module's name.
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_cli.project_install.preflight import preflight_apply
from yoke_cli.project_install import source_dev
from yoke_cli.project_install.files import MODE_COPY, MODE_KEY, MODE_SOURCE_LINK
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.uninstall import uninstall
from yoke_cli.project_install.validate import validate_bundle_for_project
from yoke_cli.project_install.transport import resolve_bundle as _resolve_bundle


def install(
    repo_root: str | Path | None = None,
    project_id: Optional[int] = None,
    explicit_env: Optional[str] = None,
    config_path: str | Path | None = None,
    *,
    operation: str = "install",
    mode: Optional[str] = None,
    owns_registration: bool = False,
    resolved_bundle: Tuple[Dict[str, Any], str] | None = None,
) -> Dict[str, Any]:
    """Install (or refresh — same code path) the project-local layer.

    The run writes only paths Git does not track and keeps the files it
    creates out of ``git status`` through the clone's exclude file. It never
    stages, commits, fetches, moves a branch, rewrites a remote or pushes, so
    any branch, dirty tree or unborn repository is a valid target. An HTTPS
    GitHub remote gets Yoke's credential helper in local Git config.
    ``mode`` is retained for direct callers; source-link setup routes to
    ``yoke dev setup``. ``owns_registration`` says the caller wrote the
    checkout mapping for this install, so uninstall may retire it like one
    install registered itself. Setup passes the bundle it already checked
    before registering the checkout.
    """
    root = files_layer.resolve_repo_root(repo_root)
    if not (root / ".git").exists() or not checkout_gate.is_git_checkout(root):
        raise ProjectInstallError(
            f"project_git_required: {root} is not a Git checkout root; "
            "run `git init` in that folder, then rerun project install."
        )
    resolved_mode, reason = source_dev.resolve_mode(root, mode)
    print(
        f"yoke project {operation}: delivery strategy = {resolved_mode} ({reason})",
        file=sys.stderr,
    )
    resolved_id, explicit_given = _resolve_project_id(root, project_id, config_path)
    bundle, source = resolved_bundle or _resolve_bundle(
        resolved_id, explicit_env=explicit_env, config_path=config_path
    )
    validate_bundle_for_project(bundle, resolved_id)
    assert_install_repository(root, resolved_id, config_path=config_path, explicit_env=explicit_env)
    from yoke_cli.project_install.install_recovery import (
        PENDING_REL,
        clear_staging_leftovers,
    )

    clear_staging_leftovers(root)
    try:
        git_credentials = github_project_setup.attach_helper(root, config_path=config_path)
    except github_project_setup.GitHubProjectSetupError as exc:
        raise ProjectInstallError(str(exc)) from exc
    tracked, writable, prior, _ = git_boundary.writable_inputs(root, bundle)
    preflight_apply(root, writable, prior, {}, tracked=tracked)
    # Register between bundle resolution and apply: the fetch has already
    # validated the project id against the env (a 404 aborts before any
    # mapping is recorded), and an unwritable machine config fails fast
    # BEFORE the repo is touched. A mapping left by a later apply failure
    # is the same durable state `yoke project register` produces — a
    # plain rerun completes the install from it.
    registered = _register_in_machine_config(
        root, resolved_id, config_path, explicit_given
    )
    owned = (
        registered
        or owns_registration
        or owned_cleanup.registration_intended(root, config_path)
    )
    report = repository_layer.write_repository_layer(
        root,
        bundle,
        operation=operation,
        source=source,
        mode=resolved_mode,
    )
    if owned:
        owned_cleanup.record_registration(root, resolved_id, config_path)
    report["git_credentials"] = git_credentials
    from yoke_harness.harness_setup_reconcile import reconcile_harness_setup

    setup = reconcile_harness_setup(paths=[root])
    report["harness_setup"] = setup.payload()
    report.setdefault("warnings", []).extend(
        row.line() for row in setup.rows if row.outcome in ("refused", "failed")
    )
    report["machine_config_newly_registered"] = registered
    try:
        from yoke_cli.project_install.harness_machine_persist import (
            persist_install_glue,
        )

        persist_install_glue(root, int(resolved_id), report)
    except Exception as exc:
        report.setdefault("warnings", []).append(
            f"harness machine report was not persisted: {exc}"
        )
    # A just-initialized repository has no HEAD; the snapshot sync reads it.
    report["snapshot_sync"] = sync_local_snapshot_for_write(
        project=str(resolved_id),
        repo_root=str(root),
        integration_target=None,
        session_id=None,
    )
    (root / PENDING_REL).unlink(missing_ok=True)
    return report


def refresh(
    repo_root: str | Path | None = None,
    project_id: Optional[int] = None,
    explicit_env: Optional[str] = None,
    config_path: str | Path | None = None,
    *,
    mode: Optional[str] = None,
) -> Dict[str, Any]:
    return install(
        repo_root,
        project_id,
        explicit_env,
        config_path,
        operation="refresh",
        mode=mode,
    )


def _resolve_project_id(
    repo_root: Path,
    explicit: Optional[int],
    config_path: str | Path | None,
) -> Tuple[int, bool]:
    """Resolve the machine's project checkout mapping.

    An explicit project id may introduce a mapping but cannot disagree with
    the registered checkout. All connections share the same entry.
    """
    mapped = machine_config.project_id(repo_root, config_path)
    if mapped is not None:
        if explicit is not None and int(explicit) != mapped:
            raise ProjectInstallError(
                f"checkout {repo_root} is mapped to project_id {mapped} for "
                f"this machine; refusing requested project_id {int(explicit)}"
            )
        if explicit is not None:
            return mapped, True
        return mapped, False

    if explicit is not None:
        return int(explicit), True
    raise ProjectInstallError(
        f"no project id for {repo_root}: pass --project-id N (the install "
        "will register the checkout mapping in machine config), or run "
        "`yoke project register` first"
    )


def _register_in_machine_config(
    repo_root: Path,
    project_id: int,
    config_path: str | Path | None,
    explicit_given: bool,
) -> bool:
    """Register the checkout->project mapping when install introduced it."""
    if not explicit_given:
        return False
    if machine_config.project_id(repo_root, config_path) is not None:
        return False
    owned_cleanup.intend_registration(repo_root, config_path)
    machine_config_writer.register_project(
        main_checkout(repo_root),
        project_id,
        reassign=False,
        path=config_path,
    )
    return True


__all__ = [
    "MODE_COPY",
    "MODE_KEY",
    "MODE_SOURCE_LINK",
    "ProjectInstallError",
    "apply_bundle",
    "install",
    "refresh",
    "uninstall",
]
