"""A free root the Windows client could not resolve refuses only its users.

The calls below are the complete tool inputs Claude Code sent on a native
Windows host where Git Bash could not resolve ``/tmp``.
"""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath

import pytest

from runtime.api.domain.lint_session_cwd_test_helpers import (
    seed_item,
    seed_item_claim,
)
from runtime.api.fixtures.machine_config_test import register_machine_checkout
from runtime.api.fixtures.pg_testdb import test_database
from yoke_contracts.harness_shell_tools import payload_shell_kind
from yoke_contracts.hook_runner.bash_paths import BashPathResolutionError
from yoke_contracts.hook_runner.shell_parse import parse_for_shell
from yoke_contracts.hook_runner.client_facts import WRITE_TARGETS_KEY, read_client_fact
from yoke_contracts.hook_runner.session_cwd import client_machine_home_fact
from yoke_core.domain import lint_session_cwd
from yoke_core.hooks.types import HookContext, Outcome
from yoke_harness.hooks import client_write_targets as targets

SESSION_ID = "session-optional-free-roots"
ITEM_ID = 2198
REPO = PureWindowsPath("C:/Users/yokeqa/repo")
LANE = "C:/Users/yokeqa/repo/.worktrees/YOK-2198"
HOME = "C:/Users/yokeqa"
FAILURE = (
    "git_bash_path_resolution_failed: Git for Windows could not resolve "
    "'{root}' (cygpath exited 1: cannot open mount table); check its "
    "cygpath.exe installation and retry."
)
UNRESOLVED = {
    root: FAILURE.format(root=root)
    for root in ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders", "/dev")
}

RECORDED_BASH = {
    "command": "yoke sessions identity",
    "description": "Show current Yoke session identity",
}
RECORDED_POWERSHELL = {
    "command": (
        "Get-Command cygpath.exe -ErrorAction SilentlyContinue; Get-Command git.exe | "
        "Select-Object -ExpandProperty Source; git --version; Test-Path "
        "'C:\\Program Files\\Git\\usr\\bin\\cygpath.exe'; $env:PATH -split ';' | "
        "Select-String -Pattern 'git' -SimpleMatch"
    ),
    "description": "Check git bash / cygpath installation via PowerShell",
}
RECORDED_TMP_DIAGNOSIS = {
    "command": (
        'which cygpath.exe; cygpath -w /tmp 2>&1; echo "---"; ls -la /tmp 2>&1 | '
        "head -5; echo \"---\"; echo $PATH | tr ':' '\\n' | grep -i git"
    ),
    "description": "Diagnose git-bash cygpath/tmp resolution for root cause",
}


@pytest.fixture(autouse=True)
def claimed_windows_lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    scratch = tmp_path / "server-scratch"
    scratch.mkdir()
    monkeypatch.setenv("YOKE_SCRATCH_ROOT", str(scratch))
    with test_database() as conn:
        register_machine_checkout(
            tmp_path / "machine-config", Path(str(REPO)), 1, create_checkout=False
        )
        seed_item(conn, item_id=ITEM_ID, branch="YOK-2198", repo_path=REPO)
        seed_item_claim(conn, SESSION_ID, item_id=ITEM_ID)
        yield


class _WindowsOs:
    """The collector's ``os`` as a native Windows client reports it."""

    name = "nt"

    def __getattr__(self, attribute):
        return getattr(os, attribute)


@pytest.fixture(autouse=True)
def windows_collector(monkeypatch: pytest.MonkeyPatch):
    """Collect on a Windows client whose Git Bash cannot resolve free roots."""
    original = targets._resolve

    def resolve(raw, cwd, shell="bash"):
        for root in UNRESOLVED:
            if shell == "bash" and (raw == root or raw.startswith(root + "/")):
                raise BashPathResolutionError(FAILURE.format(root=raw))
        return original(raw, cwd, shell)

    def unavailable_mount_roots(roots):
        assert set(roots) == set(UNRESOLVED)
        return {}

    monkeypatch.setattr(targets, "git_bash_mount_roots", unavailable_mount_roots)
    monkeypatch.setattr(targets, "_resolve", resolve)
    monkeypatch.setattr(targets, "os", _WindowsOs())


def _collected(tool_name: str, tool_input: dict) -> dict:
    payload = {
        "session_id": SESSION_ID,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "cwd": LANE,
        **client_machine_home_fact(HOME),
    }
    command = str(tool_input.get("command") or "")
    payload.update(
        targets.write_targets_fact(
            payload, parse_for_shell(command, payload_shell_kind(payload))
        )
    )
    return payload


def _decide(tool_name: str, tool_input: dict):
    payload = _collected(tool_name, tool_input)
    return lint_session_cwd.evaluate(
        HookContext(
            event_name="PreToolUse",
            executor_family="claude",
            executor_surface="claude-cli",
            payload=payload,
            tool_name=tool_name,
            session_id=SESSION_ID,
            remote=True,
        )
    )


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [("Bash", RECORDED_BASH), ("PowerShell", RECORDED_POWERSHELL)],
)
def test_recorded_calls_proceed_when_free_roots_did_not_resolve(tool_name, tool_input):
    assert _decide(tool_name, tool_input).outcome is Outcome.NOOP


def test_a_call_naming_the_unresolved_root_refuses_with_the_converter_error():
    decision = _decide("Bash", RECORDED_TMP_DIAGNOSIS)
    assert decision.outcome is Outcome.DENY
    assert "cygpath exited 1: cannot open mount table" in decision.message


def test_an_unresolved_root_grants_no_free_path_authority():
    from yoke_contracts.free_paths import free_path_prefixes, is_under_free_path_prefix
    from yoke_contracts.hook_runner.bash_paths import client_path_scope

    facts = {"windows": True, "home": HOME, "mount_paths": {}, "unresolved": UNRESOLVED}
    with client_path_scope(facts):
        assert free_path_prefixes() == ()
        assert not is_under_free_path_prefix("C:/Users/yokeqa/AppData/Local/Temp/x")
        with pytest.raises(ValueError, match="cannot open mount table"):
            is_under_free_path_prefix("/tmp/x")


def test_a_resolved_root_still_grants_free_path_authority():
    from yoke_contracts.free_paths import is_under_free_path_prefix
    from yoke_contracts.hook_runner.bash_paths import client_path_scope

    temp = "C:/Users/yokeqa/AppData/Local/Temp"
    unresolved = {root: text for root, text in UNRESOLVED.items() if root != "/tmp"}
    facts = {"windows": True, "mount_paths": {"/tmp": temp}, "unresolved": unresolved}
    with client_path_scope(facts):
        assert is_under_free_path_prefix(temp + "/x")
        assert is_under_free_path_prefix("/tmp/x")


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("PowerShell", {"command": "Get-ChildItem /tmp"}),
        ("Write", {"file_path": "/tmp", "content": "x"}),
    ],
)
def test_another_shells_reading_grants_no_unresolved_git_bash_root(
    tool_name, tool_input, monkeypatch
):
    monkeypatch.delenv("TMPDIR", raising=False)
    from yoke_contracts.free_paths import free_path_prefixes, is_under_free_path_prefix
    from yoke_contracts.hook_runner.bash_paths import client_path_scope

    payload = _collected(tool_name, tool_input)
    facts = read_client_fact(payload, WRITE_TARGETS_KEY)["bash_paths"]
    assert "/tmp" not in facts["mount_paths"]
    with client_path_scope(facts):
        assert free_path_prefixes() == ()
        assert not is_under_free_path_prefix("C:/tmp/probe.txt")


def test_an_existing_denial_still_refuses():
    write = {"command": "echo x > C:/Users/yokeqa/repo/.worktrees/YOK-9999/main.py"}
    assert _decide("Bash", write).outcome is Outcome.DENY
