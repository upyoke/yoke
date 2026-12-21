"""Native PowerShell recipes with the shared staging and assertion contract."""

import time

from yoke_contracts.machine_qa_failures import (
    WINDOWS_TERMINAL_LAUNCH_RECOVERY,
    WINDOWS_TERMINAL_LAUNCH_TIMEOUT,
)
from yoke_contracts.machine_qa_result_safety import redact_machine_qa_value
from yoke_contracts.runtime_ports.ssh_windows_host_operations import (
    get_ssh_windows_host_operations,
)
from yoke_contracts.test_machine_types import HostActionResult
from yoke_core.domain.machine_qa_operator_browser import reauthorize_command
from yoke_core.domain.machine_qa_setup_exit import marker_exit_code
from yoke_core.domain.native_windows_operator_gate import run_operator_gate
from yoke_core.domain.ssh_mac_terminal_recipe_support import (
    stage_recipe_files,
    run_command_recipe,
    recipe_assertion_failures,
)


def execute_recipe(
    control,
    *,
    entry_surface,
    required_completion,
    config,
    progress_callback=None,
    allowed_operator_urls=(),
):
    staged_ok, staged, extra_secrets = stage_recipe_files(
        config["stage_files"], upload_bytes=control._upload_bytes
    )
    secrets = (*control.secret_values, *extra_secrets)
    try:
        if not staged_ok:
            return HostActionResult(
                False,
                {
                    "staged_files": staged,
                    "recovery": "Repair the declared source and remote owner-only path.",
                },
                "terminal_stage_file_failed",
            )
        if config["execution_mode"] == "ssh-command":
            result = run_command_recipe(
                control._run,
                entry_surface=entry_surface,
                config=config,
                staged=staged,
                secret_values=secrets,
            )
        else:
            terminal = get_ssh_windows_host_operations().WindowsTerminal(control)
            result = _interactive(
                control,
                terminal,
                entry_surface,
                required_completion,
                config,
                progress_callback,
                secrets,
                control._pending_terminal_size,
                allowed_operator_urls,
            )
        return HostActionResult(
            result.ok,
            redact_machine_qa_value(
                {
                    **result.evidence,
                    "staged_files": staged,
                    "connection": control.check_connection().evidence,
                },
                secrets,
            ),
            result.error_code,
        )
    finally:
        paths = [row["remote_path"] for row in staged]
        if paths:
            removed = control.run_command(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    "foreach($p in $args){Remove-Item -LiteralPath $p -Force -ErrorAction Stop}",
                    *paths,
                ]
            )
            if removed.returncode:
                raise RuntimeError(
                    "windows_recipe_cleanup_failed: remove the case staged files before releasing its lease"
                )


def _step_deadline(action, deadline):
    """A step's own ready bound, never past the case's wall-clock bound."""
    bound = action.get("ready_timeout_seconds")
    if bound is None:
        return deadline
    return min(deadline, time.monotonic() + float(bound))


def _stalled(terminal, action, rows, field, code):
    """Fail with the console as it stood, so the evidence names what was missing."""
    screen = terminal.transcript()
    row = {
        "key": str(action["step"]),
        "reached": False,
        "transcript": screen,
        "missing": [v for v in action.get(field, []) if v not in screen],
    }
    try:
        row.update(terminal.capture_window())
    except RuntimeError as exc:
        row["capture_error"] = str(exc)
    rows.append(row)
    return HostActionResult(
        False,
        {
            "steps": rows,
            "transcript": screen,
            "terminal_backend": "windows-console",
            "recovery": f"Step {action['step']!r} never showed {row['missing']}; "
            "read its transcript and screenshot, then correct the case or the "
            "product.",
        },
        code,
    )


def _interactive(
    control, terminal, entry, required, config, progress, secrets, size, operator_urls
):
    deadline = time.monotonic() + float(config["max_wall_seconds"])
    rows = []
    try:
        if not terminal.launch(entry, size):
            return HostActionResult(
                False,
                {
                    "terminal_backend": "windows-console",
                    "recovery": WINDOWS_TERMINAL_LAUNCH_RECOVERY,
                },
                WINDOWS_TERMINAL_LAUNCH_TIMEOUT,
            )
        for action in config["actions"]:
            if action.get("operator_gate"):
                failed = run_operator_gate(
                    control,
                    terminal,
                    action,
                    rows,
                    tuple(operator_urls),
                    progress,
                    reauthorize_command(config),
                )
                if failed is not None:
                    return failed
                if rows[-1]["key"] in config["capture_checkpoints"] and (
                    "sha256" not in rows[-1]
                ):
                    rows[-1].update(terminal.capture_window())
                continue
            text = terminal.wait_for(
                action.get("ready_text", []), _step_deadline(action, deadline), progress
            )
            if text is None:
                return _stalled(
                    terminal, action, rows, "ready_text",
                    "windows_terminal_readiness_timeout",
                )
            for key in action["keys"]:
                if key.startswith("paste_file:"):
                    key = (
                        terminal.control.read_remote_text(key.removeprefix("paste_file:"))
                        or ""
                    )
                if not terminal.send(key, submit=False):
                    raise RuntimeError(
                        "windows_terminal_input_failed: unlock and focus the native console before retrying"
                    )
            wait = float(action.get("wait_seconds", config["step_delay"]))
            if time.monotonic() + wait > deadline:
                raise RuntimeError(
                    "windows_recipe_timeout: shorten action delays or raise the case wall-time bound"
                )
            time.sleep(wait)
            text = terminal.wait_for(
                action.get("completion_text", []), deadline, progress
            )
            if text is None:
                return _stalled(
                    terminal, action, rows, "completion_text",
                    "windows_terminal_completion_timeout",
                )
            row = {
                "key": str(action["step"]),
                "reached": bool(text.strip()),
                "transcript": text,
            }
            if row["key"] in config["capture_checkpoints"]:
                row.update(terminal.capture_window())
            rows.append(row)
        combined = "\n".join(row["transcript"] for row in rows)
        failures = recipe_assertion_failures(
            combined,
            expected_text=config["expected_text"],
            post_checks=config["post_checks"],
            secret_values=secrets,
            terminal_exit_code=marker_exit_code(terminal.transcript()),
        )
        completed = any(row["key"] == required and row["reached"] for row in rows)
        ok = completed and not failures
        return HostActionResult(
            ok,
            {
                "steps": rows,
                "transcript": combined,
                "assertion_failures": failures,
                "terminal_backend": "windows-console",
            },
            None if ok else "terminal_completion_not_proved",
        )
    finally:
        if not terminal.close():
            raise RuntimeError(
                "windows_terminal_cleanup_failed: stop the test console process tree before releasing its lease"
            )
