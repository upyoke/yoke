"""Cursor's machine hook steps aside in PowerShell when the project owns the event."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.hook_runner.config_owner import (
    CURSOR_PROJECT_CONFIG_OWNER,
    CURSOR_USER_CONFIG_OWNER,
)
from yoke_contracts.hook_runner.cursor_response import cursor_allow_stdout
from yoke_contracts.hook_shell_command import (
    hook_command_owner,
    hook_command_start_problem,
    windows_hook_command,
)

_VERBS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop")


@pytest.mark.parametrize("verb", _VERBS)
def test_the_guard_keeps_the_machine_entry_recognisable(verb) -> None:
    command = windows_hook_command("cursor", verb, CURSOR_USER_CONFIG_OWNER)

    assert command.startswith("if ($env:CURSOR_PROJECT_DIR) ")
    assert hook_command_owner(command) == CURSOR_USER_CONFIG_OWNER
    assert f"yoke hook evaluate {verb} --harness cursor --config-owner cursor-user" in command
    # Start checks see the `if` builtin, so the entry still counts as startable.
    assert hook_command_start_problem({"command": command}, harness_id="cursor") == ""


def test_only_cursors_machine_owner_gets_the_guard() -> None:
    for harness, owner in (
        ("cursor", CURSOR_PROJECT_CONFIG_OWNER),
        ("claude-code", "claude-user"),
        ("claude-code", "claude"),
    ):
        assert windows_hook_command(harness, "Stop", owner).startswith("yoke hook evaluate ")


def _project_hooks(
    folder: Path,
    verbs,
    *,
    owner: str = CURSOR_PROJECT_CONFIG_OWNER,
    events=None,
    version=1,
) -> None:
    """Write a project hooks.json with each verb's entry under its native events."""
    (folder / ".cursor").mkdir(parents=True, exist_ok=True)
    hooks: dict = {}
    for verb in verbs:
        for event in events or HARNESS_MACHINE_HOOKS["cursor"].native_events_for(verb):
            hooks.setdefault(event, []).append(
                {"command": windows_hook_command("cursor", verb, owner), "timeout": 30}
            )
    (folder / ".cursor" / "hooks.json").write_text(
        json.dumps({"version": version, "hooks": hooks}), encoding="utf-8"
    )


def _run(tmp_path: Path, verb: str, project_dir: str) -> tuple[str, bool]:
    """Run the rendered machine command in PowerShell with a recording fake yoke."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    marker = tmp_path / "yoke-started"
    probe = bin_dir / "probe.py"
    probe.write_text(
        f"open({str(marker)!r}, 'w').write('started')\n", encoding="utf-8"
    )
    (bin_dir / "yoke.cmd").write_text(
        f'@"{sys.executable}" "{probe}" %*\r\n@exit /b 0\r\n', encoding="utf-8"
    )
    environment = dict(os.environ)
    environment["PATH"] = f"{bin_dir}{os.pathsep}{environment['PATH']}"
    environment["CURSOR_PROJECT_DIR"] = project_dir
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            windows_hook_command("cursor", verb, CURSOR_USER_CONFIG_OWNER),
        ],
        capture_output=True,
        text=True,
        env=environment,
        cwd=tmp_path,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip(), marker.exists()


@pytest.mark.windows
@pytest.mark.windows_only(reason="executes the rendered PowerShell hook command")
@pytest.mark.parametrize("verb", ["SessionStart", "UserPromptSubmit", "PreToolUse"])
def test_a_project_owned_event_steps_aside_without_starting_yoke(tmp_path, verb) -> None:
    project = tmp_path / "project with spaces"
    _project_hooks(project, [verb])

    stdout, started = _run(tmp_path, verb, str(project))

    assert not started
    assert stdout == cursor_allow_stdout(verb)


@pytest.mark.windows
@pytest.mark.windows_only(reason="executes the rendered PowerShell hook command")
def test_cursors_slash_prefixed_drive_path_is_read_as_the_folder(tmp_path) -> None:
    project = tmp_path / "project"
    _project_hooks(project, ["SessionStart"])

    stdout, started = _run(tmp_path, "SessionStart", "/" + project.as_posix())

    assert not started and stdout == ""


@pytest.mark.windows
@pytest.mark.windows_only(reason="executes the rendered PowerShell hook command")
@pytest.mark.parametrize(
    ("case", "verb"),
    [
        ("other_event", "SessionStart"),
        ("entry_under_another_event_key", "SessionStart"),
        ("one_of_two_native_events_missing", "PreToolUse"),
        ("wrong_version", "SessionStart"),
        ("machine_owner_only", "SessionStart"),
        ("malformed", "SessionStart"),
        ("missing", "SessionStart"),
    ],
)
def test_anything_the_guard_cannot_prove_falls_through_to_yoke(
    tmp_path, case, verb
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    if case == "other_event":
        _project_hooks(project, ["Stop"])
    elif case == "entry_under_another_event_key":
        _project_hooks(project, [verb], events=["stop"])
    elif case == "one_of_two_native_events_missing":
        # PreToolUse runs on beforeShellExecution and preToolUse; the project
        # hook must own both, or non-shell tools would lose their hook.
        _project_hooks(project, [verb], events=["beforeShellExecution"])
    elif case == "wrong_version":
        _project_hooks(project, [verb], version=2)
    elif case == "machine_owner_only":
        _project_hooks(project, [verb], owner=CURSOR_USER_CONFIG_OWNER)
    elif case == "malformed":
        (project / ".cursor").mkdir()
        (project / ".cursor" / "hooks.json").write_text("{not json", encoding="utf-8")

    _stdout, started = _run(tmp_path, verb, str(project))

    assert started
