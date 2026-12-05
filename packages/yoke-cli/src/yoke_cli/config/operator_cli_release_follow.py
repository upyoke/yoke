"""Keep this machine's installed CLI on the release its active connection serves.

An https relay re-execs into every release it observes its plane serving, so
its start is the event that says "the plane now serves this release". The relay
for the machine's ``active_env`` — hosted, self-hosted or a fork's own plane,
and exactly one per machine — then compares the installed CLI with the release
it runs and, whenever the CLI is not exactly that release, runs the official
installer for exactly that release from the machine's recorded distribution
origin — the relay's own code, so even a CLI too old to know
`yoke update --version` is moved. While setup Apply holds the machine lock,
follow defers and retries during relay upkeep. While a governed QA walk's
mission scratch is on this machine, follow likewise defers so the installed
client stays the exact build that walk is testing; the walk's own walk-end, or
the reset that clears an aborted walk's scratch, hands the machine back and the
next upkeep follows. Explicit transitions (`yoke update`, `yoke setup`) are not
held. The guard is checked again just before the installer activates a release,
so an attempt that began before walk-start still stops. The outcome is recorded in
``operator-cli-follow.json`` in the relay state directory; a CLI left behind
also warns when it sends a command to the active connection.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from yoke_contracts.project_contract.install_manifest import has_install_manifest
from yoke_contracts.refusal_recovery import compose_refusal
from yoke_contracts.timestamps import iso8601_now
from yoke_contracts.machine_config import runtime as machine_config
from yoke_contracts.machine_config.schema_projects import mapped_checkouts
from yoke_contracts.qa_mission_scratch import (
    local_mission_scratch_root,
    local_mission_walks,
)

from yoke_cli.config import cli_release_runtime, project_update, self_update
from yoke_cli.config import onboard_apply_lock
from yoke_cli import operating_layer_drift
from yoke_contracts.shell_path_state import tool_bin_dir
from yoke_contracts.machine_config.relay_instance import strip_relay_owned_python_state
from yoke_cli.transport.installed_cli_staleness import update_recovery

FOLLOW_RECORD_NAME = "operator-cli-follow.json"
DEFERRED_SETUP_ACTIVE = "deferred_setup_active"
DEFERRED_QA_WALK_ACTIVE = "deferred_qa_walk_active"
#: Outcomes the relay retries on each upkeep cycle until the holder lets go.
DEFERRED_OUTCOMES = frozenset({DEFERRED_SETUP_ACTIVE, DEFERRED_QA_WALK_ACTIVE})
PROBE_TIMEOUT_SECONDS = 30
SOURCE_VERSION = "source"

Runner = Callable[..., subprocess.CompletedProcess[str]]


def follow_release(
    release: str,
    state_dir: Path,
    *,
    run: Runner = subprocess.run,
    executable: Path | None = None,
) -> dict[str, Any]:
    """Install exactly *release* as the operator CLI unless it already is.

    The installed CLI is probed and installed outside the relay's own Python
    activation; inside it, the launcher imports the relay's release and
    reports that version as its own.
    """
    target = release.strip()
    yoke = executable or cli_release_runtime.operator_launcher_path(Path(tool_bin_dir()))
    record: dict[str, Any] = {"release": target, "cli": str(yoke), "at": iso8601_now()}
    try:
        with onboard_apply_lock.acquire():
            if held := _qa_walk_hold(record, state_dir):
                return held
            return _follow_locked(target, yoke, record, state_dir, run)
    except onboard_apply_lock.OnboardApplyBusy:
        return _finish(record, state_dir, DEFERRED_SETUP_ACTIVE)


def _follow_locked(
    target: str, yoke: Path, record: dict[str, Any], state_dir: Path, run: Runner
) -> dict[str, Any]:
    if not yoke.is_file():
        return _finish(record, state_dir, "no_installed_cli")
    env = strip_relay_owned_python_state()
    before = _version(run, yoke, env)
    record["before"] = before
    if before == target:
        record["project_refresh"] = _refresh_checkouts(yoke, run, env)
        return _finish(record, state_dir, "current")
    if before == SOURCE_VERSION:
        # A source-checkout launcher is updated with git, never by an installer.
        return _finish(record, state_dir, "source_checkout")
    if held := _qa_walk_hold(record, state_dir):
        return held
    try:
        self_update.install_release(
            self_update.resolve_target(version=target), str(yoke), env=env
        )
        detail = None
    except self_update.SelfUpdateError as exc:
        detail = str(exc) or type(exc).__name__
    except Exception as exc:  # noqa: BLE001 - the relay keeps serving; the record names it
        detail = f"{type(exc).__name__}: {exc}"
    record["after"] = _version(run, yoke, env)
    if detail is None and record["after"] == target:
        record["project_refresh"] = _refresh_checkouts(yoke, run, env)
        return _finish(record, state_dir, "updated")
    record["error"] = detail or "the installer produced no output"
    record["recovery"] = update_recovery(target)
    return _finish(record, state_dir, "update_failed")


def _qa_walk_hold(record: dict[str, Any], state_dir: Path) -> dict[str, Any] | None:
    """Defer while a governed walk's scratch says this machine is under test."""
    root = local_mission_scratch_root()
    try:
        walks = local_mission_walks(root)
    except OSError as exc:
        # Unknown is held: replacing a client under test cannot be undone.
        record["qa_walk_error"] = f"could not list {root}: {exc}"
    else:
        if not walks:
            return None
        record["qa_walks"] = walks
    record["qa_scratch_root"] = str(root)
    record["recovery"] = (
        "nothing while the walk runs; its walk-end, or `yoke test-machine reset` "
        f"after an aborted walk, clears {root} and the next relay upkeep installs "
        f"{record['release']}"
    )
    return _finish(record, state_dir, DEFERRED_QA_WALK_ACTIVE)


def _refresh_checkouts(yoke: Path, run: Runner, env: dict[str, str]) -> list[dict]:
    results = []
    for checkout, _ in mapped_checkouts(machine_config.load_config()):
        root = Path(checkout).expanduser()
        if not root.is_dir() or not has_install_manifest(root):
            results.append({"path": str(root), "status": "skipped"})
            continue
        try:
            result = project_update.refresh_checkout(str(yoke), root, run=run, env=env)
            result = {**result, "path": str(root)}
            if result["status"] == "source_dev":
                result["status"] = "skipped"
        except Exception as exc:  # noqa: BLE001 - one checkout cannot stop the relay
            result = {
                "path": str(root),
                "status": "failed",
                "reason": f"{type(exc).__name__}: {exc}",
                "recovery": operating_layer_drift.refresh_command(root),
            }
            print(_refresh_line(result), file=sys.stderr)
        results.append(result)
    return results


def _refresh_line(result: dict) -> str:
    reason = " ".join(str(result["reason"]).split())
    return compose_refusal(
        f"Project refresh needed: {result['path']}: {reason}",
        recovery=result["recovery"],
    )


def refresh_skip_lines() -> list[str]:
    """Machine-local failed refreshes that still have a stale installed layer."""
    try:
        from yoke_contracts.machine_config.relay_instance import resolve_relay_instance

        instance = resolve_relay_instance(
            environment=machine_config.load_config()["active_env"]
        )
        record = json.loads((instance.state_dir / FOLLOW_RECORD_NAME).read_text(encoding="utf-8"))
        failures = [
            result
            for result in record.get("project_refresh", [])
            if result.get("status") == "failed"
            and operating_layer_drift.stale_installed_layer(Path(result["path"]))
        ]
        lines = [_refresh_line(result) for result in failures[:5]]
        if len(failures) > 5:
            lines.append(
                f"{len(failures) - 5} more failed checkouts in {instance.state_dir / FOLLOW_RECORD_NAME}"
            )
        return lines
    except Exception:  # noqa: BLE001 - advisories never prevent session startup
        return []


def _version(run: Runner, yoke: Path, env: dict[str, str]) -> str:
    try:
        completed = run(
            [str(yoke), "--version"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_SECONDS,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def _finish(record: dict[str, Any], state_dir: Path, outcome: str) -> dict[str, Any]:
    record["outcome"] = outcome
    if outcome == "updated":
        print(
            f"Installed CLI follows served release {record['release']}.",
            file=sys.stderr,
        )
    elif outcome == "update_failed":
        print(
            compose_refusal(
                f"OPERATOR-CLI-FOLLOW-FAILED: installed CLI {record.get('before')!r} could not be moved to served release {record['release']}: {record['error']}.",
                recovery=f"{record['recovery']}.",
            ),
            file=sys.stderr,
        )
    try:
        (state_dir / FOLLOW_RECORD_NAME).write_text(
            json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
    except OSError as exc:
        print(f"could not record the CLI follow outcome: {exc}", file=sys.stderr)
    return record


__all__ = [
    "DEFERRED_OUTCOMES",
    "DEFERRED_QA_WALK_ACTIVE",
    "DEFERRED_SETUP_ACTIVE",
    "FOLLOW_RECORD_NAME",
    "follow_release",
]
