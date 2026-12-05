"""Claude settings regions a project install seeds.

Split out of :mod:`install_bundle_project` so the bundle assembler stays small.
Owns the Claude permissions and status-line regions the install seeds into
the excluded ``.claude/settings.local.json``.
"""

from __future__ import annotations

from typing import Any, Dict


def managed_bundle_keys() -> Dict[str, Any]:
    """The Claude settings regions of the install bundle."""
    return {
        "claude_settings_permissions": claude_settings_permissions_region(),
        "claude_settings_status_line": claude_settings_status_line_region(),
    }


def claude_settings_permissions_region() -> Dict[str, Any]:
    """The permissions region a project's ``.claude/settings.local.json`` needs.

    Single source: the Claude substrate renderer's permission contract. Without
    these a fresh project prompts on every Bash/Edit/Monitor call.
    """
    from yoke_core.domain.agents_render_claude import CLAUDE_PERMISSIONS

    return {
        "allow": list(CLAUDE_PERMISSIONS["allow"]),
        "auto_memory_enabled": False,
    }


def claude_settings_status_line_region() -> Dict[str, Any]:
    """The status line an installed project needs to attest served context.

    Single source: the Claude substrate renderer, so the command a customer
    project runs and the one this repo runs cannot drift.
    """
    from yoke_core.domain.agents_render_claude import CLAUDE_STATUS_LINE

    return dict(CLAUDE_STATUS_LINE)


__all__ = [
    "claude_settings_permissions_region",
    "claude_settings_status_line_region",
    "managed_bundle_keys",
]
