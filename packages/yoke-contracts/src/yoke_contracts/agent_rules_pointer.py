"""Where Yoke's agent rules ship, and the short pointer every session gets.

The judgment rules no command can check ship once per machine with the Yoke
engine, at ``docs/public/agents/rules.md`` under the install-bundle tree:
the source checkout this code runs from, or ``yoke_core/install_bundle_tree``
inside an installed release (the wheel resource boundary owned with
YOK-5803). Every session's orientation carries one pointer line to that
file, and each harness adds the channels its native trials proved
(``HarnessMachineHooks.rules_channels``): Claude Code reads a personal
rules file, Cursor needs the file on its sandbox Read Allowlist.

The path changes when a release updates, so every hook's machine self-heal
rewrites the personal placements; nothing caches it.
"""

from __future__ import annotations

import os
from importlib import util as importlib_util
from pathlib import Path
from typing import Optional

from yoke_contracts.install_binding import source_checkout_root

#: The rules file, relative to the install-bundle tree root.
RULES_RELATIVE_PATH = "docs/public/agents/rules.md"
#: The packaged tree a built yoke-core wheel carries.
PACKAGED_TREE_PACKAGE = "yoke_core.install_bundle_tree"
#: Overrides the tree root, as the install bundle does.
TREE_ROOT_ENV = "YOKE_SERVER_TREE_ROOT"

#: Rule channels a harness can declare beside the orientation pointer.
ORIENTATION_CHANNEL = "orientation"
CLAUDE_PERSONAL_RULES_CHANNEL = "personal_rules_file"
CURSOR_SANDBOX_READ_CHANNEL = "sandbox_read_allowlist"

#: Claude Code loads every ``~/.claude/rules/*.md`` at launch for every
#: project, before project rules (code.claude.com/docs/en/memory).
CLAUDE_PERSONAL_RULES_FILE = "rules/yoke.md"


def _packaged_rules() -> Optional[Path]:
    try:
        spec = importlib_util.find_spec(PACKAGED_TREE_PACKAGE)
    except (ImportError, ValueError):
        return None
    locations = list(spec.submodule_search_locations or []) if spec else []
    for location in locations:
        candidate = Path(location) / RULES_RELATIVE_PATH
        if candidate.is_file():
            return candidate
    return None


def shipped_rules_path() -> Optional[Path]:
    """The absolute rules file this engine ships, or ``None`` when absent."""
    declared = os.environ.get(TREE_ROOT_ENV, "").strip()
    if declared:
        candidate = Path(declared) / RULES_RELATIVE_PATH
        return candidate if candidate.is_file() else None
    checkout = source_checkout_root(__file__)
    if checkout is not None:
        candidate = checkout / RULES_RELATIVE_PATH
        return candidate if candidate.is_file() else None
    return _packaged_rules()


def rules_pointer_line(path: Path) -> str:
    """The one orientation line that points a session at the rules."""
    return (
        f"Yoke rules: read `{path}` before project work; it holds the judgment "
        "rules no command can check. Give every child agent this path."
    )


def claude_personal_rules_text(path: Path) -> str:
    """The personal Claude rules file: the same pointer, scoped to projects."""
    return (
        "# Yoke\n\n"
        "<!-- Written by Yoke setup and refreshed by its hooks; "
        "`yoke uninstall` removes it. -->\n\n"
        "In a Yoke project (a checkout with a `.yoke/` folder), read "
        f"`{path}` before project work; it holds the judgment rules no "
        "command can check. Give every child agent this path.\n"
    )


__all__ = [
    "CLAUDE_PERSONAL_RULES_CHANNEL",
    "CLAUDE_PERSONAL_RULES_FILE",
    "CURSOR_SANDBOX_READ_CHANNEL",
    "ORIENTATION_CHANNEL",
    "RULES_RELATIVE_PATH",
    "claude_personal_rules_text",
    "rules_pointer_line",
    "shipped_rules_path",
]
