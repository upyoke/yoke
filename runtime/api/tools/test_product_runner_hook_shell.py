"""Product-smoke replay runs each rendered hook in the shell its harness runs it in."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from runtime.api.tools import product_runner_hooks as hooks
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.hook_shell_command import windows_hook_command

ROOT = Path(__file__).resolve().parents[3]


def receipt(outcome):
    envelope = {
        "hook_event_name": "PreToolUse",
        "context": {"decision_outcome": outcome, "chain_length": 1, "timed_out": False},
    }
    return {"event_id": "receipt", "envelope": json.dumps(envelope)}


class ClaudeReplay:
    """Stand-in runner that records the argv each hook step is handed."""

    def __init__(self, tmp_path):
        self.env = {"HOME": str(tmp_path / "home")}
        self.argv = {}

    def run(self, name, argv, *, cwd, stdin, accepted=(0,)):
        self.argv[name] = argv
        self.outcome = "deny" if name == "claude-deny" else "allow"
        code = 2 if self.outcome == "deny" else 0
        return SimpleNamespace(returncode=code, stdout="", stderr="BLOCKED" * (code == 2))

    def document(self, name, argv, *, cwd):
        if argv[1] != "sessions":
            return {"rows": [receipt(self.outcome)]}
        return {"rows": [{"executor": "claude-code", "workspace": str(cwd)}]}


def test_claude_replay_hands_the_rendered_command_to_its_hook_shell(
    tmp_path, monkeypatch
):
    command = windows_hook_command("claude-code", "PreToolUse", "claude")
    project = tmp_path / "project"
    (project / ".claude").mkdir(parents=True)
    entry = [{"hooks": [{"type": "command", "command": command}]}]
    settings = {"hooks": {"SessionStart": entry, "PreToolUse": entry}}
    (project / ".claude/settings.json").write_text(json.dumps(settings))
    monkeypatch.setattr(hooks, "HARNESS_CONFIGS", {"claude": hooks.HARNESS_CONFIGS["claude"]})
    commands = ClaudeReplay(tmp_path)

    hooks.replay_hooks(ROOT, project, commands, "yoke")

    expected = hooks.hook_shell_argv("claude-code", command)
    assert commands.argv == {
        step: expected for step in ("claude-session-start", "claude-allow", "claude-deny")
    }


def git_bash_at(tmp_path, monkeypatch, *, bash):
    sh = tmp_path / "Git/bin/sh.exe"
    sh.parent.mkdir(parents=True)
    sh.write_text("")
    if bash:
        sh.with_name("bash.exe").write_text("")
    monkeypatch.setattr(hooks, "project_command_shell", lambda platform_name: str(sh))
    return sh.with_name("bash.exe")


@pytest.mark.parametrize(
    ("harness", "shell"),
    [("codex", "cmd"), ("cursor", "powershell"), ("claude-code", "git-bash")],
)
def test_windows_argv_follows_the_declared_hook_shell(tmp_path, monkeypatch, harness, shell):
    bash = git_bash_at(tmp_path, monkeypatch, bash=True)
    assert HARNESS_MACHINE_HOOKS[harness].windows_hook_shell == shell
    argv = hooks.hook_shell_argv(harness, "yoke hook", windows=True)
    launcher = {
        "cmd": os.environ.get("COMSPEC", "cmd.exe"),
        "powershell": "powershell.exe",
        "git-bash": str(bash),
    }[shell]
    assert argv[0] == launcher and argv[-1] == "yoke hook"
    assert hooks.hook_shell_argv(harness, "yoke hook", windows=False) == [
        "/bin/sh",
        "-c",
        "yoke hook",
    ]


def test_missing_git_bash_refuses_with_its_recovery(tmp_path, monkeypatch):
    git_bash_at(tmp_path, monkeypatch, bash=False)
    with pytest.raises(ValueError, match="git_bash_unavailable: .*reinstall Git for Windows"):
        hooks.hook_shell_argv("claude-code", "yoke hook", windows=True)


@pytest.mark.windows
@pytest.mark.windows_only(reason="executes native Windows hook shells")
@pytest.mark.parametrize("harness", sorted(HARNESS_MACHINE_HOOKS))
def test_native_replay_passes_only_the_hook_arguments_and_its_exit_status(
    tmp_path, harness
):
    """The rendered text, replayed as the harness runs it, reaches yoke unchanged."""
    bin_dir = tmp_path / "launcher bin"
    project = tmp_path / "project with spaces"
    bin_dir.mkdir()
    project.mkdir()
    probe = bin_dir / "probe.py"
    probe.write_text(
        "import json, sys\n"
        "print(json.dumps({'stdin': sys.stdin.read(), 'args': sys.argv[1:]}))\n"
        "sys.exit(7)\n",
        encoding="utf-8",
    )
    (bin_dir / "yoke.cmd").write_text(
        f'@"{sys.executable}" "{probe}" %*\r\n@exit /b %errorlevel%\r\n',
        encoding="utf-8",
    )
    (bin_dir / "yoke").write_text(
        f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "{probe.as_posix()}" "$@"\n',
        encoding="utf-8",
    )
    command = windows_hook_command(harness, "SessionStart", "claude")
    result = subprocess.run(
        hooks.hook_shell_argv(harness, command),
        input='{"hook":"input"}',
        capture_output=True,
        text=True,
        cwd=project,
        env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"},
        check=False,
    )
    assert result.returncode == 7, result.stderr
    assert json.loads(result.stdout) == {
        "stdin": '{"hook":"input"}',
        "args": f"hook evaluate SessionStart --harness {harness} --config-owner claude".split(),
    }
