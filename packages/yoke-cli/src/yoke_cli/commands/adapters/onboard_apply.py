"""Apply/report adapter helpers for ``yoke setup``."""

from __future__ import annotations

from yoke_contracts.onboard_destinations import DESTINATION_LOCAL

from yoke_cli.config import onboard as onboard_config
from yoke_cli.config import onboard_apply_lock
from yoke_cli.config import onboard_apply_report
from yoke_cli.config import onboard_wizard
from yoke_cli.config import path_doctor
from yoke_cli.config import path_repair_plan
from yoke_cli.config import setup_release_follow, setup_release_start
from yoke_cli.project_install.validate import CliReleaseMismatch
from yoke_cli.config.onboard_error_friendly import friendly_permission_error


def apply_with_durable_report(
    kwargs: dict,
    tui_progress=None,
    *,
    install_health: bool | None = None,
) -> dict:
    """Run setup's report or Apply under the durable run report.

    ``install_health`` runs the install readiness checks after Apply; by
    default they run exactly when no wizard renders its own progress.
    """
    if not isinstance(kwargs.get("path_repair"), dict):
        kwargs = {
            **kwargs,
            "path_repair": path_repair_plan.build(path_doctor.diagnose()),
        }
    report_kwargs = {
        key: value
        for key, value in kwargs.items()
        if key not in ("resume_run_id", "resume_payload", "board_art")
    }
    if not report_kwargs.get("apply"):
        return onboard_config.build_report(**report_kwargs)

    preview_kwargs = {**report_kwargs, "apply": False, "check_identity": False}
    preview = onboard_config.build_report(**preview_kwargs)
    with onboard_apply_lock.acquire(str(kwargs.get("resume_run_id") or "")):
        return _run_locked_apply(
            preview,
            kwargs,
            report_kwargs,
            tui_progress,
            install_health=install_health,
        )


def _run_locked_apply(
    preview: dict,
    kwargs: dict,
    report_kwargs: dict,
    tui_progress=None,
    *,
    install_health: bool | None = None,
) -> dict:
    if install_health is None:
        install_health = tui_progress is None
    writer = onboard_apply_report.ApplyReportWriter.start(preview, kwargs)

    def progress(action: str, target: str, status: str) -> None:
        if status == "running":
            writer.step_started(action, target)
        elif status == "done":
            writer.step_done(action, target)
        elif status == "skipped":
            writer.step_skipped(action, target)
        elif status in ("incomplete", "failed"):
            # A step that reported its own failure ends there; its report fragment
            # (stored below) carries the cause and recovery.
            writer.step_incomplete(action, target)
        if tui_progress is not None:
            tui_progress(action, target, status)

    from yoke_cli.config import onboard_install_receipts

    try:
        try:
            if kwargs.get("destination") != DESTINATION_LOCAL:
                setup_release_start.check_at_apply(str(kwargs.get("api_url") or ""))
            with onboard_install_receipts.recording(writer):
                report = onboard_config.build_report(**report_kwargs, progress=progress)
        except CliReleaseMismatch as mismatch:
            # Still under the apply lock: the relay's release follow waits.
            followed = setup_release_follow.install_served(
                mismatch, kwargs, writer.payload["run_id"]
            )
            if not mismatch.server:  # Bundle validation interrupted a running step.
                writer.fail(followed)
            writer.payload["final_status"] = setup_release_follow.FINAL_STATUS
            writer.payload["cli_followed_release"] = followed.record()
            writer.write()
            raise followed from mismatch
    except setup_release_follow.ReleaseFollowed:
        raise
    except Exception as exc:  # noqa: BLE001
        writer.fail(exc)
        summary = writer.summary()
        raise onboard_wizard.WizardApplyError(
            str(exc),
            failed_step=summary.get("failed_step"),
            report_path=summary.get("path"),
            resume_command=summary.get("resume_command"),
        ) from exc
    if install_health:
        from yoke_cli.commands.adapters.doctor_install import setup_readiness

        report["install_health"] = setup_readiness(report, kwargs)
        writer.payload["install_health"] = report["install_health"]
    if report.get("skill_agents"):
        writer.payload["skill_agents"] = report["skill_agents"]
    writer.finish()
    if writer.payload.get("cli_followed_release"):
        report["cli_followed_release"] = writer.payload["cli_followed_release"]
    report["apply_report"] = writer.summary()
    return report


def print_failure_summary(result: onboard_wizard.WizardRunResult) -> None:
    import sys

    print(
        f"error: {friendly_permission_error(result.error or 'onboarding failed')}",
        file=sys.stderr,
    )
    if result.failed_step:
        print(f"failed step: {result.failed_step}", file=sys.stderr)
    if result.report_path:
        print(f"report: {result.report_path}", file=sys.stderr)
    if result.resume_command:
        print(f"resume: {result.resume_command}", file=sys.stderr)


__all__ = ["apply_with_durable_report", "print_failure_summary"]
