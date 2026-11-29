"""Harness manifest rendering — Yoke-shaped manifest schema in one place.

Claude, Codex, and Cursor carry Yoke-shaped manifests in the schema documented
at ``runtime/harness/manifest-schema.md``. The renderer materializes each
from the dicts below so the manifest schema doc, the rendered files, and the
runtime consumers all see the same content.

When a manifest field changes, update the schema doc first, then the dict
below, then re-run the renderer. Drift between schema doc and rendered files
is caught by the doctor check ``HC-harness-substrate-drift`` (lane R / task 10).
"""

from __future__ import annotations

from yoke_contracts.cursor_hook_command_bytes import (
    CURSOR_HOOK_COMMAND_BYTE_REASON,
    CURSOR_HOOK_COMMAND_FORBIDDEN_SEQUENCES,
)
from yoke_contracts.harness_cli_manifest import (
    CLAUDE_AGENTS_MINIMUM_VERSION,
    harness_cli_manifest,
)
from yoke_contracts.harness_command_workdir import command_workdir_source
from yoke_contracts.harness_session_transcripts import (
    session_transcripts_for_harness,
)
from yoke_contracts.harness_global_skill import global_skill_for_harness
from yoke_contracts.harness_personal_agents import personal_agents_for_harness
from yoke_contracts.harness_subagent_capability import (
    subagent_capability_for_harness,
)
from yoke_contracts.harness_turn_record_capability import (
    turn_record_capability_for_harness,
)
from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness
from yoke_contracts.harness_session_permission_posture import (
    CLAUDE_SESSION_PERMISSION_POSTURE,
)
from yoke_contracts.harness_shell_tools import manifest_shell_tools
from yoke_contracts.harness_wake_capability import wake_capability_for_harness
from yoke_contracts.hook_inline_context import inline_context_bytes_for_harness
from yoke_contracts.session_control import capabilities_for_harness
from yoke_contracts.session_control.model_selection_manifest import (
    launch_model_selection_manifest,
)
from yoke_contracts.machine_hooks_render import HOOK_ROOT_EXPRESSIONS


def _session_control(harness_id: str) -> dict:
    cli = harness_cli_manifest(harness_id)
    return {
        "source": "yoke_contracts.session_control.SESSION_SURFACE_CAPABILITIES",
        "surfaces": capabilities_for_harness(harness_id),
        "inline_context_source": "yoke_contracts.hook_inline_context",
        "inline_context_bytes": inline_context_bytes_for_harness(harness_id),
        "launch_model_selection": launch_model_selection_manifest(cli.surface_id),
    }


def _agent_wake(harness_id: str) -> dict:
    fact = wake_capability_for_harness(harness_id).to_json()
    return {"source": "yoke_contracts.harness_wake_capability.HARNESS_WAKE_CAPABILITIES", **fact}


def _parallel_subagents(harness_id: str) -> dict:
    fact = subagent_capability_for_harness(harness_id).to_json()
    source = "yoke_contracts.harness_subagent_capability.HARNESS_SUBAGENT_CAPABILITIES"
    return {"source": source, **fact}


def _global_skill(harness_id: str) -> dict:
    fact = global_skill_for_harness(harness_id).to_json()
    return {"source": "yoke_contracts.harness_global_skill.HARNESS_GLOBAL_SKILLS", **fact}


def _personal_agents(harness_id: str) -> dict:
    fact = personal_agents_for_harness(harness_id).to_json()
    return {"source": "yoke_contracts.harness_personal_agents.HARNESS_PERSONAL_AGENTS", **fact}


def _turn_record(harness_id: str) -> dict:
    payload: dict = {
        "source": (
            "yoke_contracts.harness_turn_record_capability."
            "HARNESS_TURN_RECORD_CAPABILITIES"
        ),
    }
    payload.update(turn_record_capability_for_harness(harness_id).to_json())
    return payload


def _session_transcripts(harness_id: str) -> dict:
    payload: dict = {
        "source": (
            "yoke_contracts.harness_session_transcripts.HARNESS_SESSION_TRANSCRIPTS"
        ),
    }
    payload.update(session_transcripts_for_harness(harness_id).to_json())
    return payload


def _shell_tools(harness_id: str) -> dict:
    return {
        "source": "yoke_contracts.harness_shell_tools.HARNESS_SHELL_TOOLS",
        "tools": manifest_shell_tools(harness_id),
    }


def _machine_hooks(harness_id: str) -> dict:
    payload: dict = {
        "source": "yoke_contracts.harness_machine_hooks.HARNESS_MACHINE_HOOKS"
    }
    payload.update(machine_hooks_for_harness(harness_id).to_json())
    return payload


_CLAUDE_CLI = harness_cli_manifest("claude-code")
_CODEX_CLI = harness_cli_manifest("codex")
_CURSOR_CLI = harness_cli_manifest("cursor")


# Claude manifest — runtime/harness/claude/manifest.json
CLAUDE_MANIFEST: dict = {
    "harness_id": _CLAUDE_CLI.harness_id,
    "cli": _CLAUDE_CLI.to_json(),
    "runtime_minimums": {
        "wrapper_only": f"claude-code >= {CLAUDE_AGENTS_MINIMUM_VERSION} with native AGENTS.md enabled",
        "hook_enhanced": f"claude-code >= {CLAUDE_AGENTS_MINIMUM_VERSION} with native AGENTS.md enabled",
        "tested_locally": "claude-code with Opus 4.7",
    },
    "bootstrap": {
        "spec_path": "runtime/harness/bootstrap-spec.json",
        "mechanisms": [
            "harness_native_config",
            "user_prompt_submit_hook",
        ],
    },
    "identity": {
        "executor": "claude-code",
        "provider_source": "runtime",
        "model_source": "runtime",
        "workspace_source": "payload_cwd_then_git_root",
        "command_workdir_source": command_workdir_source(_CLAUDE_CLI.harness_id),
    },
    "supports": {
        "command_source": "shared_yoke_registry",
        "disabled_entrypoints": [],
        "disabled_downstream_paths": [],
        "optional_local_affordances": [
            "session_start_hook",
            "user_prompt_submit_hook",
            "pre_tool_use_hook",
            "post_tool_use_hook",
            "stop_hook",
        ],
    },
    "session_control": _session_control(_CLAUDE_CLI.harness_id),
    "agent_wake": _agent_wake(_CLAUDE_CLI.harness_id),
    "parallel_subagents": _parallel_subagents(_CLAUDE_CLI.harness_id),
    "global_skill": _global_skill(_CLAUDE_CLI.harness_id),
    "personal_agents": _personal_agents(_CLAUDE_CLI.harness_id),
    "turn_record": _turn_record(_CLAUDE_CLI.harness_id),
    "session_transcripts": _session_transcripts(_CLAUDE_CLI.harness_id),
    "machine_hooks": _machine_hooks(_CLAUDE_CLI.harness_id),
    "session_permission_posture": CLAUDE_SESSION_PERMISSION_POSTURE.to_json(),
    "shell_tools": _shell_tools(_CLAUDE_CLI.harness_id),
    "worktree_hook_enablement": {
        "config_path": ".claude/settings.json",
        "operations": [
            "verify_hook_config",
            "verify_environment_export",
        ],
        # YOK-5675: native Windows Claude reads no main-checkout local settings in a lane.
        "lane_local_settings": {"path": ".claude/settings.local.json", "platforms": ["win32"]},
        "environment": {
            "root_variable": "YOKE_ROOT",
            "root_expression": HOOK_ROOT_EXPRESSIONS["claude-code"],
        },
    },
    "telemetry": {
        "canonical_source": "yoke_core",
        "optional_local_sources": ["hook_logs"],
    },
    "fallback": {
        "when_hooks_missing": "wrapper_only",
        "when_path_unsupported": "return unsupported to core",
    },
    "canonical_agents": {
        "source": "runtime/harness/bootstrap-spec.json#canonical_agents",
        "consumption": "generated",
    },
}


# Codex manifest — runtime/harness/codex/manifest.json
CODEX_MANIFEST: dict = {
    "harness_id": _CODEX_CLI.harness_id,
    "cli": _CODEX_CLI.to_json(),
    "runtime_minimums": {
        "wrapper_only": f"codex >= {harness_cli_manifest('codex').minimum_engine_version} with native project discovery",
        "hook_enhanced": "codex >= 0.128.0-alpha.1 with hooks enabled",
        "tested_locally": "0.128.0-alpha.1",
    },
    "bootstrap": {
        "spec_path": "runtime/harness/bootstrap-spec.json",
        "mechanisms": [
            "harness_native_config",
            "optional_session_start_hook",
        ],
    },
    "identity": {
        "executor": "codex",
        "provider_source": "runtime",
        "model_source": "runtime",
        "workspace_source": "payload_cwd_then_git_root",
        "command_workdir_source": command_workdir_source(_CODEX_CLI.harness_id),
    },
    "supports": {
        "command_source": "shared_yoke_registry",
        "disabled_entrypoints": [],
        "disabled_downstream_paths": [],
        "optional_local_affordances": [
            "session_start_hook",
            "user_prompt_submit_hook",
            "pre_tool_use_hook",
            "post_tool_use_hook",
            "stop_hook",
        ],
    },
    "session_control": _session_control(_CODEX_CLI.harness_id),
    "agent_wake": _agent_wake(_CODEX_CLI.harness_id),
    "parallel_subagents": _parallel_subagents(_CODEX_CLI.harness_id),
    "global_skill": _global_skill(_CODEX_CLI.harness_id),
    "personal_agents": _personal_agents(_CODEX_CLI.harness_id),
    "turn_record": _turn_record(_CODEX_CLI.harness_id),
    "session_transcripts": _session_transcripts(_CODEX_CLI.harness_id),
    "machine_hooks": _machine_hooks(_CODEX_CLI.harness_id),
    "shell_tools": _shell_tools(_CODEX_CLI.harness_id),
    "worktree_hook_enablement": {
        "config_path": ".codex/hooks.json",
        "operations": [
            "verify_hook_config",
            "verify_environment_export",
        ],
        "environment": {
            "root_variable": "YOKE_ROOT",
            "root_expression": HOOK_ROOT_EXPRESSIONS["codex"],
        },
    },
    "telemetry": {
        "canonical_source": "yoke_core",
        "optional_local_sources": ["hook_logs"],
    },
    "fallback": {
        "when_hooks_missing": "wrapper_only",
        "when_path_unsupported": "return unsupported to core",
    },
    "canonical_agents": {
        "source": "runtime/harness/bootstrap-spec.json#canonical_agents",
        "consumption": "generated",
    },
}


# Cursor manifest — runtime/harness/cursor/manifest.json
#
# Affordance caveat the schema cannot yet express per surface: on the
# non-interactive terminal agent (`cursor-agent -p`), the prompt-submit and
# stop hooks never fire — only the IDE surface delivers them — so
# orientation rides the session-start hook, which fires on both surfaces.
CURSOR_MANIFEST: dict = {
    "harness_id": _CURSOR_CLI.harness_id,
    "cli": _CURSOR_CLI.to_json(),
    "runtime_minimums": {
        "wrapper_only": f"cursor-agent >= {harness_cli_manifest('cursor').minimum_engine_version} with native project discovery",
        "hook_enhanced": (
            "cursor-agent >= 2026.07.23 / Cursor IDE >= 3.14 (hooks.json v1)"
        ),
        "tested_locally": "cursor-agent 2026.08.25-3e8eec8",
    },
    "bootstrap": {
        "spec_path": "runtime/harness/bootstrap-spec.json",
        "mechanisms": [
            "harness_native_config",
            "optional_session_start_hook",
        ],
    },
    "identity": {
        "executor": "cursor",
        "provider_source": "payload",
        "model_source": "payload",
        "workspace_source": "payload_workspace_roots_then_cwd",
        "command_workdir_source": command_workdir_source(_CURSOR_CLI.harness_id),
    },
    "supports": {
        "command_source": "shared_yoke_registry",
        "disabled_entrypoints": [],
        "disabled_downstream_paths": [],
        "optional_local_affordances": [
            "session_start_hook",
            "user_prompt_submit_hook",
            "pre_tool_use_hook",
            "post_tool_use_hook",
            "stop_hook",
        ],
    },
    "session_control": _session_control(_CURSOR_CLI.harness_id),
    "agent_wake": _agent_wake(_CURSOR_CLI.harness_id),
    "parallel_subagents": _parallel_subagents(_CURSOR_CLI.harness_id),
    "global_skill": _global_skill(_CURSOR_CLI.harness_id),
    "personal_agents": _personal_agents(_CURSOR_CLI.harness_id),
    "turn_record": _turn_record(_CURSOR_CLI.harness_id),
    "session_transcripts": _session_transcripts(_CURSOR_CLI.harness_id),
    "machine_hooks": _machine_hooks(_CURSOR_CLI.harness_id),
    "shell_tools": _shell_tools(_CURSOR_CLI.harness_id),
    "worktree_hook_enablement": {
        "config_path": ".cursor/hooks.json",
        "operations": [
            "verify_hook_config",
            "verify_environment_export",
        ],
        "environment": {
            "root_variable": "YOKE_ROOT",
            "root_expression": HOOK_ROOT_EXPRESSIONS["cursor"],
        },
        "command_byte_restrictions": {
            "source": (
                "yoke_contracts.cursor_hook_command_bytes"
                ".CURSOR_HOOK_COMMAND_FORBIDDEN_SEQUENCES"
            ),
            "forbidden_sequences": list(CURSOR_HOOK_COMMAND_FORBIDDEN_SEQUENCES),
            "reason": CURSOR_HOOK_COMMAND_BYTE_REASON,
        },
    },
    "telemetry": {
        "canonical_source": "yoke_core",
        "optional_local_sources": ["hook_logs", "transcript_logs"],
    },
    "fallback": {
        "when_hooks_missing": "wrapper_only",
        "when_path_unsupported": "return unsupported to core",
    },
    "canonical_agents": {
        "source": "runtime/harness/bootstrap-spec.json#canonical_agents",
        "consumption": "generated",
    },
}
