"""Where each harness reads user-level hooks, and which events Yoke puts there.

Yoke installs its hooks once per machine, in each harness's user config, so
every session on the machine registers, receives messages and runs the full
hook chains: in a project checkout, in its linked lanes (which carry no
untracked project files), and outside any project. Outside a project only
machine-scope guards apply (``yoke hook evaluate`` resolves the folder first).
A project config that still holds Yoke entries owns those events, and the
user-level invocation steps aside (``yoke hook evaluate`` reads
``project_configs`` before evaluating anything), so one evaluation runs per
native event.

This module is the single source for those facts. The renderer copies each
entry into ``runtime/harness/<dir>/manifest.json`` under ``machine_hooks``
(documented in ``runtime/harness/manifest-machine-hooks.md``); the installer,
the step-aside rule, uninstall and doctor read it from here.

Each set equals the harness's project hook set (measured in the STEALTH
native trials YOK-5675, YOK-5676 and YOK-5677: every machine hook fired once
per logical occurrence in checkouts and lanes), so moving a project from
project hooks to machine hooks changes no chain.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from yoke_contracts.agent_rules_pointer import (
    CLAUDE_PERSONAL_RULES_CHANNEL,
    CURSOR_SANDBOX_READ_CHANNEL,
    ORIENTATION_CHANNEL,
)
from yoke_contracts.hook_runner.config_owner import (
    CLAUDE_USER_CONFIG_OWNER,
    CODEX_USER_CONFIG_OWNER,
    CURSOR_USER_CONFIG_OWNER,
)


#: The user-level hooks-file trust a harness requires before running it.
TrustKind = Literal["none", "codex_trusted_hash"]

#: The shell a harness hands a Windows hook command to. ``cmd``: the command
#: line runs under ``%COMSPEC% /C`` and its exit status passes through.
#: ``powershell``: Windows PowerShell; PowerShell 5.1 ``-Command`` turns a
#: native command's status into 0 or 1, so the command must exit with
#: ``$LASTEXITCODE`` itself. ``git-bash``: Git Bash when Git for Windows is
#: installed, else Windows PowerShell; the same ``$LASTEXITCODE`` ending works
#: in both (Git Bash expands it to nothing and ``exit`` keeps the last status),
#: and under Git Bash a POSIX command such as ``/bin/sh -c ...`` starts.
WindowsHookShell = Literal["cmd", "powershell", "git-bash"]

#: Codex's edit tools share one matcher in every Yoke hooks file.
CODEX_EDIT_MATCHER = "apply_patch|Write|Edit"
#: Cursor's shell gate is ``beforeShellExecution``; every other tool reaches
#: ``preToolUse`` through this JavaScript regex.
CURSOR_NON_SHELL_TOOL_MATCHER = "^(?!Shell$).+$"

#: Retired machine-hook markers. Install and uninstall delete entries that
#: carry one; nothing reads them for any other purpose.
RETIRED_USER_HOOK_MARKERS: tuple[str, ...] = (
    "YOKE_CURSOR_LIFECYCLE_ROOT=1",
    "yoke-cursor-stop-canary",
)


@dataclass(frozen=True)
class MachineHookEvent:
    """One native event Yoke writes into the user config."""

    native_event: str
    verb: str
    matcher: Optional[str] = None

    def to_json(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "native_event": self.native_event,
            "verb": self.verb,
        }
        if self.matcher is not None:
            payload["matcher"] = self.matcher
        return payload


@dataclass(frozen=True)
class HarnessMachineHooks:
    """One harness's user-level hook location, events and install rules."""

    harness_id: str
    home: str
    home_env: str
    user_config: str
    config_owner: str
    project_configs: tuple[str, ...]
    # True: the harness reads project configs in every folder from the session
    # folder up to the repository root; False: only the folder it opened.
    project_config_in_ancestors: bool
    events: tuple[MachineHookEvent, ...]
    trust: TrustKind
    # Seconds the harness lets one hook command run before it kills it: the
    # value Yoke writes into the hook entry, or the harness default when Yoke
    # writes none. Every hook budget stays below the shortest of these.
    hook_timeout_seconds: int
    windows_hook_shell: WindowsHookShell
    # Where the agent-rules pointer reaches this harness's sessions
    # (yoke_contracts.agent_rules_pointer); orientation reaches every one.
    rules_channels: tuple[str, ...] = (ORIENTATION_CHANNEL,)
    deferrals: tuple[str, ...] = ()

    def home_path(self, environ: Optional[Mapping[str, str]] = None) -> Path:
        """The harness configuration home, independent of application installation."""
        env = os.environ if environ is None else environ
        override = env.get(self.home_env) if self.home_env else None
        if override:
            return Path(override).expanduser()
        base = env.get("HOME") or str(Path.home())
        return Path(base) / self.home.removeprefix("~/")

    def user_config_path(self, environ: Optional[Mapping[str, str]] = None) -> Path:
        return self.home_path(environ) / self.user_config

    def trust_config_path(self, environ: Optional[Mapping[str, str]] = None) -> Path:
        """The user config under its resolved folder, as Codex keys trust.

        Codex resolves a symlinked home before matching ``trusted_hash``
        entries (measured on codex-cli 0.161.0 with a /tmp home), so trust
        minted under the literal path would never match.
        """
        path = self.user_config_path(environ)
        return path.parent.resolve() / path.name

    def display_path(self) -> str:
        """The user config path as written to a person."""
        return f"{self.home}/{self.user_config}"

    def native_events_for(self, verb: str) -> tuple[str, ...]:
        return tuple(e.native_event for e in self.events if e.verb == verb)

    def to_json(self) -> dict[str, object]:
        return {
            "user_config_path": self.display_path(),
            "home_env": self.home_env or None,
            "config_owner": self.config_owner,
            "project_configs": list(self.project_configs),
            "project_config_in_ancestors": self.project_config_in_ancestors,
            "events": [event.to_json() for event in self.events],
            "trust": self.trust,
            "hook_timeout_seconds": self.hook_timeout_seconds,
            "windows_hook_shell": self.windows_hook_shell,
            "rules_channels": list(self.rules_channels),
            "deferrals": list(self.deferrals),
        }


HARNESS_MACHINE_HOOKS: Mapping[str, HarnessMachineHooks] = {
    "claude-code": HarnessMachineHooks(
        harness_id="claude-code",
        home="~/.claude",
        home_env="",
        user_config="settings.json",
        config_owner=CLAUDE_USER_CONFIG_OWNER,
        project_configs=(".claude/settings.json", ".claude/settings.local.json"),
        project_config_in_ancestors=False,
        # Matcherless like the project render: tool payloads carry the tool
        # name, so the runner selects each tool's chain.
        events=(
            MachineHookEvent("PreToolUse", "PreToolUse"),
            MachineHookEvent("PostToolUse", "PostToolUse"),
            MachineHookEvent("PostToolUseFailure", "PostToolUseFailure"),
            MachineHookEvent("PermissionRequest", "PermissionRequest"),
            MachineHookEvent("SessionStart", "SessionStart"),
            MachineHookEvent("SessionEnd", "SessionEnd"),
            MachineHookEvent("UserPromptSubmit", "UserPromptSubmit"),
            MachineHookEvent("Stop", "Stop"),
        ),
        trust="none",
        # Claude Code's 600 s default; SessionEnd 1.5 s unless the entry sets
        # timeout, so Yoke writes CLAUDE_SESSION_END_HOOK_TIMEOUT_S there.
        hook_timeout_seconds=600,
        # Git Bash when installed, else Windows PowerShell (Claude Code hooks
        # docs); measured on Claude desktop 6.28899.6.0, where a tracked
        # /bin/sh project hook ran through Git Bash.
        windows_hook_shell="git-bash",
        # YOK-5675: a rules file reached generic and named children; the
        # SessionStart pointer alone did not reliably force the read.
        rules_channels=(ORIENTATION_CHANNEL, CLAUDE_PERSONAL_RULES_CHANNEL),
    ),
    "codex": HarnessMachineHooks(
        harness_id="codex",
        home="~/.codex",
        home_env="CODEX_HOME",
        user_config="hooks.json",
        config_owner=CODEX_USER_CONFIG_OWNER,
        project_configs=(".codex/hooks.json",),
        project_config_in_ancestors=True,
        events=(
            MachineHookEvent("SessionStart", "SessionStart"),
            MachineHookEvent("UserPromptSubmit", "UserPromptSubmit"),
            MachineHookEvent("PreToolUse", "PreToolUse", "Bash"),
            MachineHookEvent("PreToolUse", "PreToolUse", CODEX_EDIT_MATCHER),
            MachineHookEvent("PermissionRequest", "PreToolUse", CODEX_EDIT_MATCHER),
            MachineHookEvent("PostToolUse", "PostToolUse", "Bash"),
            MachineHookEvent("PostToolUse", "PostToolUse", CODEX_EDIT_MATCHER),
            MachineHookEvent("Stop", "Stop"),
        ),
        trust="codex_trusted_hash",
        # Codex's default command-hook timeout; Yoke writes none.
        hook_timeout_seconds=600,
        # codex-rs hooks command_runner: %COMSPEC% (cmd.exe) /C "<command>".
        windows_hook_shell="cmd",
        deferrals=(
            "SessionEnd: codex-cli 0.161.0 fires a SessionEnd hook, but Yoke's "
            "Codex project hooks do not wire it; the machine-wide set matches "
            "the project set so one Yoke evaluation runs per native event.",
        ),
    ),
    "cursor": HarnessMachineHooks(
        harness_id="cursor",
        home="~/.cursor",
        home_env="",
        user_config="hooks.json",
        config_owner=CURSOR_USER_CONFIG_OWNER,
        project_configs=(".cursor/hooks.json",),
        project_config_in_ancestors=False,
        events=(
            MachineHookEvent("sessionStart", "SessionStart"),
            MachineHookEvent("beforeSubmitPrompt", "UserPromptSubmit"),
            MachineHookEvent("beforeShellExecution", "PreToolUse"),
            MachineHookEvent("preToolUse", "PreToolUse", CURSOR_NON_SHELL_TOOL_MATCHER),
            MachineHookEvent("postToolUse", "PostToolUse"),
            MachineHookEvent("postToolUseFailure", "PostToolUseFailure"),
            MachineHookEvent("preCompact", "PreCompact"),
            MachineHookEvent("stop", "Stop"),
            MachineHookEvent("sessionEnd", "SessionEnd"),
        ),
        trust="none",
        # Written into every Cursor hook entry; the platform default is
        # undocumented.
        hook_timeout_seconds=30,
        # Cursor hooks docs: the desktop app runs hook commands through
        # PowerShell; measured on Cursor 3.30.14, where /bin/sh exited 127.
        windows_hook_shell="powershell",
        # YOK-5677: a workspace Read boundary blocks the installed rules file
        # until it is on the sandbox Read Allowlist.
        rules_channels=(ORIENTATION_CHANNEL, CURSOR_SANDBOX_READ_CHANNEL),
    ),
}

#: Config owner value -> harness, for the step-aside rule.
HARNESS_BY_USER_OWNER: Mapping[str, str] = {
    spec.config_owner: harness_id for harness_id, spec in HARNESS_MACHINE_HOOKS.items()
}


def entry_commands(entry: object) -> list[str]:
    """Commands in a flat (Cursor) or nested (Claude, Codex) hook entry."""
    if not isinstance(entry, Mapping):
        return []
    commands = [entry["command"]] if isinstance(entry.get("command"), str) else []
    nested = entry.get("hooks")
    if isinstance(nested, list):
        commands.extend(
            hook["command"]
            for hook in nested
            if isinstance(hook, Mapping) and isinstance(hook.get("command"), str)
        )
    return commands


#: The setup plan step that installs the machine-wide hooks, one per harness.
MACHINE_HOOKS_PLAN_ACTION = "install-machine-hooks"


def installed_machine_hooks(
    environ: Optional[Mapping[str, str]] = None,
) -> list[HarnessMachineHooks]:
    """Harnesses whose home exists on this machine."""
    return [
        spec
        for spec in HARNESS_MACHINE_HOOKS.values()
        if spec.home_path(environ).is_dir()
    ]


def machine_hooks_for_harness(harness_id: str) -> HarnessMachineHooks:
    try:
        return HARNESS_MACHINE_HOOKS[harness_id]
    except KeyError:
        raise ValueError(f"no machine hooks declared for harness {harness_id!r}")


__all__ = [
    "CODEX_EDIT_MATCHER",
    "CURSOR_NON_SHELL_TOOL_MATCHER",
    "HARNESS_BY_USER_OWNER",
    "HARNESS_MACHINE_HOOKS",
    "HarnessMachineHooks",
    "MACHINE_HOOKS_PLAN_ACTION",
    "MachineHookEvent",
    "RETIRED_USER_HOOK_MARKERS",
    "entry_commands",
    "installed_machine_hooks",
    "machine_hooks_for_harness",
]
