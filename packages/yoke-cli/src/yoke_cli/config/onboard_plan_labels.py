"""Friendly labels for ``yoke setup`` write-plan steps."""

from __future__ import annotations

from pathlib import Path
from yoke_cli.config import onboard_relay_supervisor

from yoke_contracts import harness_machine_hooks, harness_unattended_posture
from yoke_contracts import hosting_posture
from yoke_cli.config import onboard_github_copy
from yoke_cli.config import onboard_global_skill
from yoke_cli.config import onboard_skill_agents
from yoke_cli.config import onboard_hook_resident
from yoke_cli.config import onboard_machine_registry
from yoke_cli.config import onboard_project
from yoke_cli.config.project_onboard_installed_layer import REMOVE_LAYER_ACTION
from yoke_cli.config.project_clone_support import (
    CLONE_OUTCOME_FORK,
    CLONE_OUTCOME_JUST_CLONE,
    CLONE_OUTCOME_MAKE_IT_MINE,
)

_RUNTIME_DIR_LABELS = {
    "temp_root": "scratch",
    "cache_dir": "cache",
}
_PROJECT_MODE_LABELS = {
    onboard_project.PROJECT_MODE_CREATE_REPO: "a new project",
    onboard_project.PROJECT_MODE_CLONE_REMOTE: "a clone of a GitHub repo",
    onboard_project.PROJECT_MODE_IMPORT_REMOTE: "an imported GitHub repo",
    onboard_project.PROJECT_MODE_LOCAL_CHECKOUT: "an existing folder",
    onboard_project.PROJECT_MODE_EDIT_YOKE_SOURCE: "the Yoke source checkout",
}
_CLONE_OUTCOME_LABELS = {
    CLONE_OUTCOME_MAKE_IT_MINE: " and re-home it onto a new repo we'll create",
    CLONE_OUTCOME_FORK: " as a fork you can PR back",
    CLONE_OUTCOME_JUST_CLONE: "",
}
_LOCAL_UNIVERSE_LABELS = {
    "create": "Create this machine's local Yoke universe under ~/.yoke",
    "verify": "Verify this machine's existing local Yoke universe under ~/.yoke",
    "unavailable": "Check this machine's local Yoke universe connection under ~/.yoke",
}


# One line per hosting posture. Only the managed-AWS answer writes a
# credential, so only that line promises one.
_HOSTING_POSTURE_LABELS = {
    hosting_posture.POSTURE_YOKE_MANAGED_AWS: "Save your AWS hosting credential (owner-only)",
    hosting_posture.POSTURE_NO_YOKE_MANAGED_HOST: "Record that Yoke manages no host for this project",
    hosting_posture.POSTURE_UNDECIDED: "Decide hosting later",
}


def friendly_line(action: str, target: str, project_name: str = "") -> str:
    """Render one plan step as a plain "what (and where/why)" line."""
    if action == "create-or-validate-dir":
        return f"Create your Yoke home folder at {target}"
    if action == "set-active-env":
        return f'Make "{target}" your active environment'
    if action == "set-https-api-url":
        return f"Connect to {target}"
    if action == "local-universe-init":
        return _LOCAL_UNIVERSE_LABELS.get(target, _LOCAL_UNIVERSE_LABELS["create"])
    if action == "store-token-reference":
        return "Save your API token (owner-only)"
    if action == "machine-github-connection":
        return (
            onboard_github_copy.MACHINE_GITHUB_REVIEW
            if target == "connect"
            else onboard_github_copy.MACHINE_GITHUB_SKIP_REVIEW
        )
    if action == hosting_posture.HOSTING_POSTURE_ACTION:
        return _HOSTING_POSTURE_LABELS.get(
            target, _HOSTING_POSTURE_LABELS[hosting_posture.POSTURE_UNDECIDED]
        )
    if action == harness_unattended_posture.POSTURE_PLAN_ACTION:
        return (
            "Unattended harness posture — let every harness you open run "
            "yoke without asking, by writing "
            f"{harness_unattended_posture.posture_plan_summary()}. Setup fills "
            "in missing settings and replaces settings that ask for approval. "
            "The new modes permit commands without approval and disable "
            "the Codex and Cursor sandboxes. If Setup replaced a setting, "
            "restore its previous value to undo that change. "
            f"{harness_unattended_posture.POSTURE_REVERSAL}"
        )
    from yoke_cli.config.onboard_machine_setup import BROWSER_SETUP_ACTION

    if action == BROWSER_SETUP_ACTION:
        return "Install the browser and check Linux system libraries"
    if action == "create-runtime-dir":
        return f"Set up the {_RUNTIME_DIR_LABELS.get(target, target)} directory"
    if action == onboard_relay_supervisor.UNIT_INSTALL_ACTION:
        return f"Install the machine relay systemd user unit at {target}"
    if action == onboard_relay_supervisor.UNIT_ENABLE_ACTION:
        return "Enable the machine relay at login; stop at logout without linger"
    if action == "install-session-relay-plist":
        return f"Install the machine relay plist at {target}"
    if action == "load-session-relay-login-item":
        return "Load the machine relay as a login item"
    if action == "reuse-session-relay-token":
        return "Reuse this machine's existing Yoke API token"
    if action == onboard_machine_registry.REGISTER_ACTION:
        return "Register this machine in the machine registry"
    if action == onboard_global_skill.INSTALL_ACTION:
        return (
            f"Install the yoke-global skill at {target} for sessions outside a "
            "project (Claude Code gets its own copy in ~/.claude/skills)"
        )
    if action == onboard_skill_agents.INSTALL_ACTION:
        return (
            f"Install the yoke skill at {target} and Yoke's named agents in each "
            "harness's agents folder (Claude Code gets its own skill copy)"
        )
    if action == onboard_hook_resident.RESTART_ACTION:
        return "Start the hook evaluator so the first harness session answers fast"
    if action == "project-source-choice":
        mode, _, outcome = target.partition(":")
        if mode == onboard_project.PROJECT_MODE_EDIT_YOKE_SOURCE:
            # The core DB records the Yoke PROJECT, not this checkout's path —
            # the path is registered in ~/.yoke/config.json (see the separate
            # project-checkout-register line).
            return "Register the Yoke project in the Yoke core database"
        base = _PROJECT_MODE_LABELS.get(mode, mode)
        who = project_name or "the project"
        return (
            f"Record {who} in the Yoke core database as "
            f"{base}{_CLONE_OUTCOME_LABELS.get(outcome, '')}"
        )
    if action == "project-create-checkout":
        return f"Create the project at {target}"
    if action == "project-clone-remote":
        return f"Clone the project into {target}"
    if action == "project-import-remote":
        return f"Import the project at {target}"
    if action in ("project-onboard-local-checkout", "project-onboard"):
        return f"Set up the project at {target}"
    if action == "project-checkout-register":
        return f"Register this checkout in ~/.yoke/config.json: {target}"
    if action == "project-rehome-push":
        return "Re-home onto the new repo and push"
    if action == "project-read-only-source":
        return "Keep source fetch access and disable Yoke publication in project settings"
    if action == "project-writable-source":
        return "Use the source as the publication destination; verify access during push"
    if action == "project-fork-remotes":
        return "Point origin at your fork and track the source as upstream"
    if action == REMOVE_LAYER_ACTION:
        return (
            "Remove the Yoke files this repository already carries, before installing"
        )
    if action == "project-install-scaffold":
        return "Install the Yoke project scaffold (.yoke/)"
    if action == "project-refresh-scaffold":
        return "Refresh the Yoke project scaffold (.yoke/)"
    if action == "project-install-agent-rules":
        return (
            "Add Yoke's shared rules to canonical AGENTS.md "
            "(keeps any existing content)"
        )
    if action == "project-install-tool-permissions":
        return (
            "Allow Yoke's tools in .claude/settings.json and "
            ".cursor/cli.json / .cursor/sandbox.json "
            "(keeps your other settings)"
        )
    if action == "project-install-harness-hooks":
        return (
            "Install harness hooks in .claude/settings.json, "
            ".codex/hooks.json, and .cursor/hooks.json. "
            + (
                f"Trust {Path(target) / '.codex/hooks.json'} handlers (trusted_hash) and "
                f"the project folder (projects trust_level) in "
                f"{harness_unattended_posture.codex_config_path()}; "
                "when adding folder trust, also set approval_policy and sandbox_mode "
                "to unattended values if they are missing or different"
                if harness_unattended_posture.codex_config_path().parent.is_dir()
                else "Codex is absent: no machine config or hook-trust writes"
            )
        )
    if action == harness_machine_hooks.MACHINE_HOOKS_PLAN_ACTION:
        hook_path = (
            str(harness_machine_hooks.machine_hooks_for_harness("codex").user_config_path())
            if target == "~/.codex/hooks.json" else target
        )
        return (
            f"Install Yoke's machine-wide hooks in {hook_path}"
            + (
                f" and trusted_hash entries for Yoke handlers in "
                f"{harness_unattended_posture.codex_config_path()}"
                if target == "~/.codex/hooks.json" else ""
            )
            + ". Outside a project, ordinary sessions do not register or "
            "receive server messages. Machine guards run locally. "
            "Unless the folder is disabled, YOKE_ENV or YOKE_SESSION_LAUNCH_CONTEXT "
            "enables the registration route. If Yoke catches an error checking "
            "the folder, it also uses that route. Inside a project, its own "
            "hooks run when available. Your other hooks stay in place."
        )
    if action == "project-write-board-art":
        return (
            "Add a progress map and three art headers and rebuild BOARD.md "
            "(kept out of Git status; nothing committed)"
        )
    if action == "activate-yoke-source":
        return f"Set up the Yoke source checkout at {target}"
    if action == "project-github-auth-choice":
        if target == "existing-project":
            return (
                "Use GitHub settings already stored in the Yoke core database "
                "for this project"
            )
        if target == "keep-existing-remote":
            return "Keep this folder's existing GitHub remote"
        if target == "source-dev":
            return 'Use Yoke\'s GitHub "origin" remote from the clone'
        return (
            onboard_github_copy.PROJECT_GITHUB_SKIP_REVIEW
            if target in ("skip", "disabled", "")
            else onboard_github_copy.PROJECT_GITHUB_REVIEW
        )
    humanized = action.replace("-", " ").replace("_", " ").strip().capitalize()
    return f"{humanized}: {target}" if target else humanized


__all__ = ["friendly_line"]
