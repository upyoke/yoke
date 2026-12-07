"""Interactive launch and post-UI source activation for onboarding."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Callable

from yoke_contracts import onboard_destinations
from yoke_contracts.machine_config import reader as machine_config
from yoke_contracts.machine_config.schema import ENV_OVERRIDE
from yoke_cli.config import onboard_machine_setup
from yoke_cli.config import onboard_wizard, onboard_wizard_resume_seed
from yoke_cli.config.onboard_terminal import (
    SetupTerminalError,
    require_foreground_terminal,
)


def run_wizard(
    parsed: Any,
    env_name: str,
    selected_mode: str,
    destination: str | None,
    *,
    apply_with_report: Callable[..., dict],
    print_failure: Callable[[Any], None],
) -> int:
    try:
        require_foreground_terminal()
    except SetupTerminalError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    onboard_machine_setup.prepare(machine_config.config_path(parsed.config_path))
    defaults = wizard_defaults(parsed, env_name, selected_mode, destination)
    apply_report = report_runner(parsed, apply_with_report)
    try:
        result = onboard_wizard.run_wizard(defaults, apply_report=apply_report)
    except (onboard_wizard.WizardCancelled, SetupTerminalError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if result.error:
        print_failure(result)
        return 1
    if result.cancelled and result.machine_github_saved:
        print(
            "GitHub App authorization remains saved on this machine. Run "
            "`yoke github disconnect` to remove it.",
            file=sys.stderr,
        )
    finish_pending_source_install(parsed.config_path)
    return result.exit_code


def wizard_defaults(
    parsed: Any,
    env_name: str,
    selected_mode: str,
    destination: str | None,
) -> onboard_wizard.WizardDefaults:
    """The presets every setup shell starts from, taken from the command line."""
    private_connect_alias = None
    if destination != onboard_destinations.DESTINATION_LOCAL:
        private_connect_alias = (
            parsed.env_name or os.environ.get(ENV_OVERRIDE, "").strip() or None
        )
    # A sign-in saves under the org name unless --env names it, including when
    # the picker chooses the destination later. The hosted selectors choose the
    # server, not the connection name; only --connect to a team server keeps them.
    team_server_url = (
        destination == onboard_destinations.DESTINATION_SERVER and parsed.connect_url
    )
    if not team_server_url and private_connect_alias in (
        onboard_destinations.ENV_PRODUCTION,
        onboard_destinations.ENV_STAGE,
    ):
        private_connect_alias = None
    return onboard_wizard.WizardDefaults(
        config_path=str(machine_config.config_path(parsed.config_path)),
        env_name=env_name or None,
        private_connect_alias=private_connect_alias,
        api_url=parsed.api_url,
        destination=destination,
        token=parsed.token,
        token_file=parsed.token_file,
        mode=selected_mode if (parsed.quick or parsed.advanced) else None,
        project_mode=parsed.project_mode,
        project_checkout=parsed.project_checkout,
        project_slug=parsed.project_slug,
        project_clone_outcome=parsed.project_clone_outcome,
        apply=parsed.apply,
        post_install=parsed.post_install,
        machine_github=parsed.machine_github,
        resume_answers=onboard_wizard_resume_seed.answers(parsed),
    )


def report_runner(
    parsed: Any,
    apply_with_report: Callable[..., dict],
    **apply_options: Any,
) -> Callable[..., dict]:
    """The apply callable a setup shell hands its confirmed answers to."""

    def apply_report(kwargs: dict, tui_progress=None) -> dict:
        if parsed.skip_identity_check:
            kwargs = {**kwargs, "check_identity": False}
        if parsed.resume_run_id:
            kwargs = {
                **kwargs,
                "resume_run_id": parsed.resume_run_id,
                "resume_payload": parsed.resume_payload,
            }
        return apply_with_report(kwargs, tui_progress=tui_progress, **apply_options)

    return apply_report


def finish_pending_source_install(config_path: str | None, *, stream=None) -> None:
    """Finish the editable install only after the Textual process has closed."""
    from yoke_cli.config import dev_setup
    from yoke_cli.config import project_onboard_apply

    stream = stream or sys.stdout
    root = project_onboard_apply.pop_pending_dev_install(config_path)
    if not root:
        return
    print("\nFinalizing Yoke source activation…", file=stream)
    outcome = dev_setup.run_editable_install_step(Path(root))
    if outcome.get("ok"):
        print(f"✓ `yoke` now runs from {root}.", file=stream)
        return
    print(f"⚠ Couldn't finish source activation: {outcome.get('error')}", file=stream)
    print(
        f"  Finish it with: yoke dev setup {root} --editable-install --yes",
        file=stream,
    )


__all__ = [
    "finish_pending_source_install",
    "report_runner",
    "run_wizard",
    "wizard_defaults",
]
