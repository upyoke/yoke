"""Client-local deployment-run executor."""

from __future__ import annotations

import subprocess
import sys
from typing import Callable, Dict, List, Tuple

from yoke_contracts.standard_streams import utf8_python_child_env

from yoke_cli.commands.adapters.deployment_execution_authority import (
    execution_connection_error,
)
from yoke_contracts.deployment_itemless_teaching import (
    INTERRUPTED_RUN_RECOVERY,
)

AdapterFn = Callable[[List[str]], int]
DEPLOYMENT_RUNS_EXECUTE_USAGE = (
    "yoke --env CONTROL-PLANE-ENV deployment-runs execute RUN-ID "
    "[--timeout MIN] [--fresh] "
    "[--product-repo-path PATH --image-tag TAG]"
)


def deployment_runs_execute(args: List[str]) -> int:
    """Execute or resume a run through the selected control plane."""
    if args in (["-h"], ["--help"]):
        print(f"usage: {DEPLOYMENT_RUNS_EXECUTE_USAGE}")
        print(
            "Drives runs from `yoke deployment-runs create` (which never "
            "executes) and resumes failed ones. Resuming a failed run "
            "re-enters executing at the stage that failed and does not replay "
            "completed stages. A github-actions-workflow stage that failed "
            "dispatches once more under retry:<failed GitHub run id>; a "
            "repeat resume joins that retry, and a GitHub run still active or "
            "succeeded is joined rather than dispatched again. A re-drive of "
            "a run that is not failed joins the same dispatch. A member that "
            "reopened for rework after the run froze does not fail the resume: "
            "one whose current candidate is outside the frozen lineage is set "
            "aside for a later release with a holder notice and keeps its QA "
            "for the run that enrolls it next, a contained one "
            "stays, and undetermined containment refuses naming the member and "
            "its recovery. The project "
            "checkout is resolved from the machine-config projects mapping "
            "scoped to the selected connection; a stale mapping fails the lineage preflight "
            "with the resolved path named.\n\n"
            "--product-repo-path applies only to an ITEMLESS environment "
            "deploy and requires --image-tag, which is why the two are shown "
            "together. A run carrying items resolves its product source from "
            "those items, so passing the flag there is refused rather than "
            "ignored: it would otherwise read as having pinned a checkout "
            "that the run never consulted.\n\n"
            "--env names the CONTROL-PLANE holding the run row, not the "
            "environment being deployed to. The target environment is fixed "
            "on the run at create time (--environment overrides the flow's "
            "registered target). One control plane usually serves every "
            "target, so a stage-targeted run and a prod-targeted run are "
            "both driven through the same control-plane env; the "
            "run output names both as release_control_plane=... target=...\n\n"
            "Ordinary external delivery works over HTTPS. A serving-API "
            "self-deploy is refused on HTTPS and names the paired local "
            "*-db-admin connection that keeps run state writable while the "
            "API is replaced; that connection refuses every other run with "
            "use_https_env and names the https env that drives it. Every Yoke self-release run, the stage run "
            "over HTTPS included, freezes the driver at the run's "
            "release_lineage, so the release's own code drives, rehearses "
            "and migrates and a merge landing mid-run cannot mix source. "
            "Before that freeze the installed CLI reads only each projects "
            "entry's checkout and project_id, so a release that changes the "
            "machine-config contract still ships. The driver syncs runtime "
            "dependencies from that pin's uv.lock and runs its checkout-owned "
            "Python; environment preparation "
            "refuses as DEPLOY-DRIVER-ENVIRONMENT with repair and same-run "
            "re-drive instructions. A named halt stays re-drivable. The driver records "
            "itself on the run before that freeze, so a second execute of "
            "the same run refuses by naming the live session, pid, phase, "
            "and capture. watch_tail consults that fact before blaming "
            "missing capture flags. Steering does not treat a created run "
            "with a live driver as waiting to be driven.\n\n"
            "A completed scoped QA execution settles its stage gate on the "
            "control plane and opens any required human review there. A "
            "resolved review requests continuation of this same run; "
            "re-enter it after a continuation notice. A run-scoped visual "
            "QA wait belongs to this deploy driver: inspect as an agent or "
            "assign a capable QA agent, record evidence with "
            "`yoke watch qa-plan -- --deployment-run-id RUN-ID --stage STAGE "
            "--project PROJECT`, then re-enter this run. Add `--plan PLAN` "
            "only when that stage names no cases.\n\n"
            f"{INTERRUPTED_RUN_RECOVERY}"
        )
        return 0
    if not args or not args[0].startswith("run-"):
        print("error: deployment-runs execute requires RUN-ID", file=sys.stderr)
        return 2
    if refusal := execution_connection_error(args[0]):
        print(f"error: {refusal}", file=sys.stderr)
        return 2

    # On a *-db-admin door the engine checks and declares the self-deploy
    # door itself, so a driver this adapter starts needs nothing from it.
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "yoke_core.domain.deploy_pipeline_liveness_cli",
            *args,
        ],
        env=utf8_python_child_env(),
        check=False,
    )
    return completed.returncode


TOOL_SHAPED_SUBCOMMANDS: Dict[Tuple[str, ...], AdapterFn] = {
    ("deployment-runs", "execute"): deployment_runs_execute,
}

TOOL_SHAPED_USAGE: Dict[str, str] = {
    "yoke deployment-runs execute": DEPLOYMENT_RUNS_EXECUTE_USAGE,
}


__all__ = [
    "DEPLOYMENT_RUNS_EXECUTE_USAGE",
    "TOOL_SHAPED_SUBCOMMANDS",
    "TOOL_SHAPED_USAGE",
    "deployment_runs_execute",
]
