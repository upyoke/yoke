"""Manifest-driven harness preparation for linked worktree lanes.

Yoke's machine-wide hooks serve every lane, so a lane without project hook
files is normal; a project hook file a lane does carry is verified. A
harness that reads no main-checkout local settings in a lane on some
platforms declares ``lane_local_settings``; the lane then gets a copy of the
checkout's file when it has none of its own.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple


VERIFY_HOOK_CONFIG = "verify_hook_config"
VERIFY_ENVIRONMENT_EXPORT = "verify_environment_export"


@dataclass(frozen=True)
class HookEnablementContribution:
    """One harness adapter's lane-enablement declaration."""

    harness_id: str
    config_path: str
    operations: Tuple[str, ...]
    root_env_var: str
    root_expression: str
    affordances: Tuple[str, ...]
    local_settings: Optional[str] = None


@dataclass
class HarnessEnablementReport:
    """Actions and warnings produced while preparing one harness lane."""

    harness_id: str
    actions: List[str]
    warnings: List[str]


def load_hook_enablement_contributions(
    adapter_root: Optional[str] = None,
) -> Tuple[HookEnablementContribution, ...]:
    """Load every harness's worktree contribution from its manifest."""
    root = Path(adapter_root).expanduser() if adapter_root else _default_adapter_root()
    manifest_root = root / "runtime" / "harness"
    if not manifest_root.is_dir():
        raise FileNotFoundError(
            f"harness manifests are missing: {manifest_root}; reinstall Yoke "
            "so its install bundle carries runtime/harness, then re-prepare the lane."
        )

    contributions: List[HookEnablementContribution] = []
    for manifest_path in sorted(manifest_root.glob("*/manifest.json")):
        try:
            with manifest_path.open(encoding="utf-8") as handle:
                manifest = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        enablement = manifest.get("worktree_hook_enablement")
        if not isinstance(enablement, dict):
            continue
        environment = enablement.get("environment")
        operations = enablement.get("operations")
        harness_id = manifest.get("harness_id")
        config_path = enablement.get("config_path")
        if not (
            isinstance(harness_id, str)
            and isinstance(config_path, str)
            and isinstance(operations, list)
            and all(isinstance(operation, str) for operation in operations)
            and isinstance(environment, dict)
            and isinstance(environment.get("root_variable"), str)
            and isinstance(environment.get("root_expression"), str)
        ):
            continue
        local = enablement.get("lane_local_settings")
        local_path = (
            local.get("path")
            if isinstance(local, dict) and sys.platform in (local.get("platforms") or [])
            else None
        )
        supports = manifest.get("supports") or {}
        affordances = supports.get("optional_local_affordances") or []
        if not isinstance(affordances, list):
            affordances = []
        contributions.append(
            HookEnablementContribution(
                harness_id=harness_id,
                config_path=config_path,
                operations=tuple(operations),
                root_env_var=environment["root_variable"],
                root_expression=environment["root_expression"],
                affordances=tuple(
                    value for value in affordances if isinstance(value, str)
                ),
                local_settings=local_path if isinstance(local_path, str) else None,
            )
        )
    return tuple(contributions)


def prepare_worktree_harnesses(
    source_checkout: str,
    worktree_path: str,
    *,
    adapter_root: Optional[str] = None,
) -> Tuple[HarnessEnablementReport, ...]:
    """Apply each manifest-declared hook-enablement operation to a lane."""
    source = Path(source_checkout).expanduser()
    worktree = Path(worktree_path).expanduser()
    reports: List[HarnessEnablementReport] = []
    for contribution in load_hook_enablement_contributions(adapter_root):
        report = HarnessEnablementReport(contribution.harness_id, [], [])
        if contribution.local_settings:
            _copy_local_settings(contribution.local_settings, source, worktree, report)
        target_config = worktree / contribution.config_path
        if not target_config.exists():
            if report.actions or report.warnings:
                reports.append(report)
            continue

        for operation in contribution.operations:
            _run_operation(
                operation,
                contribution,
                source,
                worktree,
                target_config,
                report,
            )
        reports.append(report)
    return tuple(reports)


def _copy_local_settings(
    rel: str, source: Path, worktree: Path, report: HarnessEnablementReport
) -> None:
    """Seed the lane's local settings from the checkout's; never overwrite."""
    origin, target = source / rel, worktree / rel
    if not origin.is_file() or target.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(origin, target)
    except OSError as exc:
        report.warnings.append(
            f"could not copy {origin} to {target} ({exc}); copy it by hand"
        )
    else:
        report.actions.append(f"copied {rel} from the checkout")


def _run_operation(
    operation: str,
    contribution: HookEnablementContribution,
    source: Path,
    worktree: Path,
    target_config: Path,
    report: HarnessEnablementReport,
) -> None:
    if operation == VERIFY_HOOK_CONFIG:
        try:
            with target_config.open(encoding="utf-8") as handle:
                payload = json.load(handle)
            if not isinstance(payload, dict):
                raise ValueError("top-level value is not an object")
            if not isinstance(payload.get("hooks"), dict):
                raise ValueError("hooks object is missing")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            report.warnings.append(f"hook config is invalid: {exc}")
        else:
            report.actions.append("verified hook config")
        return

    if operation == VERIFY_ENVIRONMENT_EXPORT:
        try:
            config_text = target_config.read_text(encoding="utf-8")
        except OSError as exc:
            report.warnings.append(f"hook config could not be read: {exc}")
        else:
            if f"{contribution.root_env_var}=" not in config_text:
                report.warnings.append(
                    f"hook commands do not export {contribution.root_env_var}"
                )
            else:
                report.actions.append(
                    f"verified {contribution.root_env_var} lane export"
                )
        return

    report.warnings.append(f"unsupported enablement operation: {operation}")


def _default_adapter_root() -> Path:
    """The tree that ships the harness manifests.

    A source checkout serves its own ``runtime/harness``; an installed Yoke
    carries them in the yoke-core wheel's packaged install-bundle tree,
    which is not an ancestor of this module.
    """
    from yoke_core.domain.install_bundle import server_tree_root

    return server_tree_root()


__all__ = [
    "HookEnablementContribution",
    "HarnessEnablementReport",
    "VERIFY_ENVIRONMENT_EXPORT",
    "VERIFY_HOOK_CONFIG",
    "load_hook_enablement_contributions",
    "prepare_worktree_harnesses",
]
