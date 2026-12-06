"""Predictable non-login shell commands for native harness hooks."""

from __future__ import annotations

import base64
import os
import re
import shlex
import shutil

from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.hook_runner.config_owner import (
    CONFIG_OWNER_ENV_VAR,
    CURSOR_PROJECT_CONFIG_OWNER,
    CURSOR_USER_CONFIG_OWNER,
)
from yoke_contracts.hook_runner.cursor_response import cursor_allow_stdout


_HOOK_PATH = (
    '"${XDG_BIN_HOME:-$HOME/.local/bin}:'
    '/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:${PATH:-}"'
)


def hook_shell_command(body: str) -> str:
    """Wrap trusted hook source without reading operator startup files."""
    if "'" in body:
        raise ValueError("hook shell body cannot contain a single quote")
    return f"/bin/sh -c 'PATH={_HOOK_PATH}; export PATH; {body}'"


#: ``yoke hook evaluate`` options that carry what a shell wrapper used to set.
HOOK_HARNESS_OPTION = "--harness"
HOOK_CONFIG_OWNER_OPTION = "--config-owner"

_OWNER = re.compile(
    rf"(?:{re.escape(CONFIG_OWNER_ENV_VAR)}=|{re.escape(HOOK_CONFIG_OWNER_OPTION)}\s+)"
    r"['\"]?([\w-]+)"
)


#: Ends a command run by Windows PowerShell or Git Bash with the hook's own
#: exit status; see ``harness_machine_hooks.WindowsHookShell``.
_POWERSHELL_EXIT = "; exit $LASTEXITCODE"


def windows_hook_command(harness_id: str, verb: str, config_owner: str | None) -> str:
    """The Windows hook command line for the shell *harness_id* runs it in.

    A bare ``yoke`` resolves ``yoke.cmd`` under cmd and PowerShell and the
    sibling ``/bin/sh`` shim under Git Bash; ``yoke hook evaluate`` itself
    sets the root, identity and owner context from these options.
    """
    command = f"yoke hook evaluate {verb} {HOOK_HARNESS_OPTION} {harness_id}"
    if config_owner:
        command += f" {HOOK_CONFIG_OWNER_OPTION} {config_owner}"
    if HARNESS_MACHINE_HOOKS[harness_id].windows_hook_shell != "cmd":
        command += _POWERSHELL_EXIT
    if harness_id == "cursor" and config_owner == CURSOR_USER_CONFIG_OWNER:
        return _cursor_project_owns_guard(verb) + command
    return command


def _cursor_project_owns_guard(verb: str) -> str:
    """Step Cursor's machine hook aside in PowerShell, before any process starts.

    Cursor runs the project's and the user's ``hooks.json`` for every event.
    When the session folder's project config owns this verb, the machine hook
    only starts ``yoke`` to reach that same conclusion. On a loaded 2-core
    Windows machine that start took seconds during a chat's first turn. The
    check mirrors ``hook_config_dedup._config_owns`` for the project file: a
    real (not symlinked) file Cursor would load (``version`` 1) holding this
    verb's ``cursor-project`` Yoke entry under every native event the verb
    runs on. It then answers exactly what the Python step-aside prints.
    Anything it cannot prove falls through to ``yoke hook evaluate``, whose
    duplicate check stays the authority.

    The guard starts with the ``if`` builtin so start checks still see a
    startable command, and its match pattern names the project owner without
    the owner option, so owner parsing still reads this entry's own owner.
    """
    reply = cursor_allow_stdout(verb)
    answer = f"'{reply}'; " if reply else ""
    pattern = (
        f"yoke hook evaluate {verb} {HOOK_HARNESS_OPTION} cursor "
        f"*{CURSOR_PROJECT_CONFIG_OWNER}*"
    )
    events = HARNESS_MACHINE_HOOKS["cursor"].native_events_for(verb)
    if not events:
        return ""
    owned = " -and ".join(
        f"@($h.hooks.'{event}' | Where-Object {{ $_.command -like '{pattern}' }}).Count"
        for event in events
    )
    return (
        "if ($env:CURSOR_PROJECT_DIR) { try { "
        "$d = $env:CURSOR_PROJECT_DIR -replace '^/([A-Za-z]:)', '$1'; "
        "$c = Join-Path $d '.cursor'; $p = Join-Path $c 'hooks.json'; "
        "if (-not ((Get-Item -LiteralPath $c -Force -ErrorAction Stop).LinkType -or "
        "(Get-Item -LiteralPath $p -Force -ErrorAction Stop).LinkType)) { "
        "$h = Get-Content -Raw -LiteralPath $p -ErrorAction Stop | ConvertFrom-Json; "
        f"if ($h.version -eq 1 -and {owned}) {{ {answer}exit 0 }} }} }} catch {{}} }}; "
    )


def hook_command_source(command: str) -> str:
    """Decode a retired PowerShell ``-EncodedCommand`` hook so refresh can replace it."""
    if " -EncodedCommand " in command:
        try:
            return base64.b64decode(command.rsplit(" ", 1)[1], validate=True).decode(
                "utf-16le"
            )
        except (ValueError, UnicodeError):
            return ""
    return command


def hook_command_owner(command: str) -> str | None:
    """The config owner a Yoke hook command carries, in any of its forms."""
    match = _OWNER.search(hook_command_source(command))
    return match.group(1) if match else None


def hook_command_for_os(command: str, windows: str) -> str:
    return windows if os.name == "nt" else command


def _git_bash_available() -> bool:
    """Whether Git for Windows' bundled ``sh.exe`` is installed on this host."""
    from yoke_contracts.project_command_shell import (
        ProjectCommandShellUnavailable,
        project_command_shell,
    )

    try:
        project_command_shell(platform_name="win32")
    except ProjectCommandShellUnavailable:
        return False
    return True


def hook_command_start_problem(handler: dict, *, harness_id: str) -> str:
    """Check the executable *harness_id* would start, without running the hook.

    On Windows a POSIX launcher such as ``/bin/sh`` starts only where the
    harness runs hook commands through Git Bash and Git for Windows is
    installed; anywhere else it cannot start.
    """
    command = handler.get("command", "")
    if harness_id == "codex" and os.name == "nt":
        command = handler.get("commandWindows", command)
    try:
        argv = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        argv = []
    launcher = argv[0].strip('"') if argv else ""
    if launcher.lower() in {
        "echo",
        "cd",
        "set",
        "exit",
        "if",
        "for",
        "call",
        "type",
        "rem",
    }:
        return ""  # Shell builtins do not have an executable to locate.
    if os.name == "nt" and launcher.startswith("/"):
        if (
            HARNESS_MACHINE_HOOKS[harness_id].windows_hook_shell == "git-bash"
            and _git_bash_available()
        ):
            return ""  # Git Bash maps the POSIX launcher to its own tools.
        return (
            f"hook_command_unstartable: {launcher} on {os.name} for {harness_id}; "
            "run yoke project install and yoke setup; install the named shell if still missing"
        )
    if not launcher or not shutil.which(launcher):
        return (
            f"hook_command_unstartable: {launcher or 'empty command'} on {os.name}; "
            "run yoke project install and yoke setup; install the named shell if still missing"
        )
    return ""


__all__ = [
    "HOOK_CONFIG_OWNER_OPTION",
    "HOOK_HARNESS_OPTION",
    "hook_command_owner",
    "hook_command_source",
    "hook_shell_command",
    "windows_hook_command",
]
