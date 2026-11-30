"""Whether a recorded named agent or ``yoke`` skill folder is still Yoke's.

The harness settings ledger records the paths Yoke wrote. A record outlives
the file: a person can delete Yoke's copy and put their own at the same path.
So repair, retired-agent cleanup and uninstall also check the content before
they overwrite or delete it. Content is Yoke's while it carries text Yoke
ships:

* A named agent has the rules pointer line. An edited Yoke agent keeps it, so
  repair still restores that agent.
* A skill folder's ``SKILL.md`` has the router heading. When ``SKILL.md`` is
  missing, ``help/SKILL.md`` decides the same way, so a damaged Yoke folder is
  restored. An empty folder holds nothing to lose and counts as Yoke's.

A link is never Yoke's, because install writes only real files and folders.
Content that cannot be read is kept.
"""

from __future__ import annotations

import os
from pathlib import Path

from yoke_contracts.agent_rules_pointer import RULES_POINTER_PREFIX
from yoke_contracts.harness_personal_agents import AGENT_PREFIX, YOKE_SKILL_NAME
from yoke_contracts.platform_links import is_link

SKILL_HEADING = "# Yoke — Command Router"
HELP_HEADING = "# /yoke help"


def _has_line(path: Path, prefix: str) -> bool:
    try:
        if is_link(path) or not path.is_file():
            return False
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return False
    return any(line.startswith(prefix) for line in lines)


def is_yoke_agent(path: Path) -> bool:
    """Whether the file at *path* is an agent Yoke wrote, edited or not."""
    return _has_line(path, RULES_POINTER_PREFIX)


def is_yoke_skill(folder: Path) -> bool:
    """Whether *folder* is the skill folder Yoke wrote, damaged or not."""
    try:
        if is_link(folder) or not folder.is_dir():
            return False
        if not any(folder.iterdir()):
            return True
    except OSError:
        return False
    if os.path.lexists(folder / "SKILL.md"):
        return _has_line(folder / "SKILL.md", SKILL_HEADING)
    return _has_line(folder / "help" / "SKILL.md", HELP_HEADING)


def replaced_by_user(path: Path) -> bool:
    """Whether a recorded path now holds content that is not Yoke's.

    Covers only named agents and the ``yoke`` skill folder; any other
    recorded path returns False and keeps its own rule.
    """
    if not os.path.lexists(path):
        return False
    if path.parent.name == "agents" and path.name.startswith(AGENT_PREFIX):
        return not is_yoke_agent(path)
    if path.parent.name == "skills" and path.name == YOKE_SKILL_NAME:
        return not is_yoke_skill(path)
    return False


__all__ = [
    "HELP_HEADING",
    "SKILL_HEADING",
    "is_yoke_agent",
    "is_yoke_skill",
    "replaced_by_user",
]
