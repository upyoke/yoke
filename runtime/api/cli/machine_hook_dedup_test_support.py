"""Project and machine hook fixtures for the machine-hook dedup tests."""

from __future__ import annotations

import json
import os
import re
import shutil
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from yoke_contracts.hook_runner.config_owner import (
    CLAUDE_CONFIG_OWNER,
    CURSOR_PROJECT_CONFIG_OWNER,
)
from yoke_contracts.hook_shell_command import windows_hook_command
from yoke_contracts.machine_hooks_render import YOKE_HOOK_EVALUATE
from yoke_core.domain.agents_render_hooks import (
    render_claude_hooks_block,
    render_codex_hooks_block,
    render_cursor_hooks_block,
)

_VERB = re.compile(rf"{re.escape(YOKE_HOOK_EVALUATE)} (\w+)")
_OWNER = {
    "claude-code": CLAUDE_CONFIG_OWNER,
    "codex": None,
    "cursor": CURSOR_PROJECT_CONFIG_OWNER,
}


def native_project_hooks(harness_id: str, hooks: dict) -> dict:
    """A project hook map in this host's command form.

    Codex carries its Windows command beside the POSIX one on every host;
    Claude and Cursor hold one command, in the host's form.
    """
    result = deepcopy(hooks)
    if harness_id != "codex" and os.name != "nt":
        return result
    for entries in result.values():
        for entry in entries:
            for handler in entry.get("hooks", [entry]):
                verb = _VERB.search(handler.get("command", ""))
                if verb is None:
                    continue
                command = windows_hook_command(harness_id, verb.group(1), _OWNER[harness_id])
                handler["commandWindows" if harness_id == "codex" else "command"] = command
    return result


def native_windows(monkeypatch, *, git_bash: bool = False) -> None:
    """Native Windows as the launchability check sees it: no ``/bin/sh``.

    Only the check's own module sees ``nt``, so pathlib in this process keeps
    its POSIX paths; ``yoke`` resolves the way ``yoke.cmd`` does on PATH, and
    *git_bash* says whether Git for Windows is installed.
    """
    from yoke_contracts import hook_shell_command as shell

    monkeypatch.setattr(shell, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(shell, "_git_bash_available", lambda: git_bash)
    monkeypatch.setattr(
        shell,
        "shutil",
        SimpleNamespace(which=lambda name: name if name == "yoke" else None),
    )


def yoke_on_path(monkeypatch) -> None:
    """``yoke`` starts wherever these tests run, as it does where setup ran."""
    from yoke_contracts import hook_shell_command as shell

    monkeypatch.setattr(
        shell,
        "shutil",
        SimpleNamespace(
            which=lambda name: name if name == "yoke" else shutil.which(name)
        ),
    )


def write_project(root: Path, harness_id: str, *, native: bool = True) -> None:
    """The project render for one harness, as a project config holds it.

    ``native`` selects this host's command form; without
    it the file keeps the server's POSIX form, as a tracked render does.
    """
    hooks = {
        "claude-code": render_claude_hooks_block,
        "codex": render_codex_hooks_block,
        "cursor": lambda: render_cursor_hooks_block()["hooks"],
    }[harness_id]()
    if native:
        hooks = native_project_hooks(harness_id, hooks)
    path = root / {
        "claude-code": ".claude/settings.json",
        "codex": ".codex/hooks.json",
        "cursor": ".cursor/hooks.json",
    }[harness_id]
    document = {"hooks": hooks}
    if harness_id == "cursor":
        document = {"version": 1, "hooks": hooks}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def environment(harness_id: str, root: Path) -> dict[str, str]:
    owner = {
        "claude-code": "claude-user",
        "codex": "codex-user",
        "cursor": "cursor-user",
    }
    env = {"YOKE_HOOK_CONFIG_OWNER": owner[harness_id], "HOME": str(root / "home")}
    if harness_id == "claude-code":
        env["CLAUDE_PROJECT_DIR"] = str(root)
    if harness_id == "cursor":
        env["CURSOR_PROJECT_DIR"] = str(root)
    return env


def payload(harness_id: str, root: Path) -> str:
    if harness_id == "cursor":
        return json.dumps(
            {"session_id": "c-1", "conversation_id": "c-1", "cwd": str(root)}
        )
    return json.dumps({"session_id": "s-1", "cwd": str(root)})
