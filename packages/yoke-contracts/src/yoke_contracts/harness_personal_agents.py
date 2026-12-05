"""Where each harness discovers Yoke's named agents and the ``yoke`` skill once per machine.

The named agents (``yoke-engineer``, ``yoke-tester`` and the other roles)
and the full ``yoke`` skill ship in yoke-core's install-bundle tree. Setup,
doctor's harness-setup fix and every session-start hook install them into
each installed harness's personal folders, so ``/yoke`` and named agents work
in a checkout that carries no Yoke files, and in a session opened outside
every project.

* The ``yoke`` skill lives once in the shared user skill folder
  ``~/.agents/skills/yoke``, which Codex and Cursor read natively
  (``skill_placement`` ``shared``). Claude Code reads only
  ``~/.claude/skills``, so it gets a real-folder copy there (``copy``), never
  a link: native Windows OpenSSH sessions run under Redirection Guard and do
  not follow a junction the user created.
* Named agents go into ``agents/`` under the harness home, one file per
  role in the harness's own format.

This module is the single source for these facts. The renderer copies
each entry into ``runtime/harness/<harness_id>/manifest.json`` under
``personal_agents`` (documented in ``runtime/harness/manifest-personal-agents.md``)
and :mod:`yoke_contracts.machine_skill_agents_install` installs from it.
``dispatch`` is ``supported`` only where a live session dispatched a
personal named agent; ``deferred`` names a surface that does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

#: The full Yoke skill's name and its folder inside the install-bundle tree.
YOKE_SKILL_NAME = "yoke"
YOKE_SKILL_SOURCE = ".agents/skills/yoke"

#: The shared user skill folder, relative to the home directory.
SHARED_SKILLS_DIR = ".agents/skills"

#: Named agent files share this prefix; the role follows it.
AGENT_PREFIX = "yoke-"

#: ``markdown``: frontmatter then body. ``codex_toml``: a
#: ``developer_instructions`` multi-line string holds the body.
AgentFormat = Literal["markdown", "codex_toml"]
Dispatch = Literal["supported", "deferred"]
#: ``shared`` reads the shared skill folder natively; ``copy`` needs its own copy.
SkillPlacement = Literal["shared", "copy"]


@dataclass(frozen=True)
class HarnessPersonalAgents:
    """One harness family's personal named-agent discovery fact."""

    agents_dir: str
    bundle_source: str
    suffix: str
    format: AgentFormat
    dispatch: Dispatch
    verified_on_surface: str
    evidence: str
    user_skills_dir: str
    skill_placement: SkillPlacement
    skill_evidence: str

    def skill_folder(self, home: Path) -> Path:
        """The folder this harness reads the ``yoke`` skill from."""
        if self.skill_placement == "shared":
            return home / SHARED_SKILLS_DIR / YOKE_SKILL_NAME
        return home / self.user_skills_dir.removeprefix("~/") / YOKE_SKILL_NAME

    def to_json(self) -> dict[str, object]:
        return {
            "agents_dir": self.agents_dir,
            "bundle_source": self.bundle_source,
            "suffix": self.suffix,
            "format": self.format,
            "skill": YOKE_SKILL_NAME,
            "user_skills_dir": self.user_skills_dir,
            "skill_placement": self.skill_placement,
            "shared_skill_dir": f"~/{SHARED_SKILLS_DIR}/{YOKE_SKILL_NAME}",
            "skill_evidence": self.skill_evidence,
            "dispatch": self.dispatch,
            "verified_on_surface": self.verified_on_surface,
            "evidence": self.evidence,
        }


HARNESS_PERSONAL_AGENTS: dict[str, HarnessPersonalAgents] = {
    "claude-code": HarnessPersonalAgents(
        agents_dir="~/.claude/agents",
        bundle_source="runtime/harness/claude/agents",
        suffix=".md",
        format="markdown",
        dispatch="supported",
        verified_on_surface="claude-desktop",
        evidence=(
            "Observed 2026-11-24 (runs 73288, 73306): a personal named agent "
            "dispatched as a Claude Desktop child on macOS and kept its "
            "agent_type and agent_id on child hooks."
        ),
        user_skills_dir="~/.claude/skills",
        skill_placement="copy",
        skill_evidence=(
            "Copy placement not yet observed live. Observed 2026-11-27: "
            "claude-cli 2.1.332 over native Windows SSH did not list a user "
            "skill reached through a ~/.claude/skills junction, which "
            "Redirection Guard refused to traverse."
        ),
    ),
    "codex": HarnessPersonalAgents(
        agents_dir="$CODEX_HOME/agents or ~/.codex/agents",
        bundle_source="runtime/harness/codex/agents",
        suffix=".toml",
        format="codex_toml",
        dispatch="supported",
        verified_on_surface="codex-cli",
        evidence=(
            "Observed 2026-11-24 (run 73284): codex-cli loaded named roles "
            "from $CODEX_HOME/agents/<name>.toml; child hooks carried "
            "agent_type (role), agent_id (child) and the parent session_id."
        ),
        user_skills_dir=f"~/{SHARED_SKILLS_DIR}",
        skill_placement="shared",
        skill_evidence=(
            "Observed 2026-10-17: codex-cli 0.161.0 started outside every "
            "project listed a user skill installed in $HOME/.agents/skills."
        ),
    ),
    "cursor": HarnessPersonalAgents(
        agents_dir="~/.cursor/agents",
        bundle_source="runtime/harness/cursor/agents",
        suffix=".md",
        format="markdown",
        dispatch="deferred",
        verified_on_surface="",
        evidence=(
            "Observed 2026-11-24 (run 73300): cursor-agent CLI did not "
            "dispatch personal named agents from ~/.cursor/agents. Yoke "
            "still installs them there; CLI dispatch of personal named "
            "agents stays deferred until a live session shows it."
        ),
        user_skills_dir=f"~/{SHARED_SKILLS_DIR}",
        skill_placement="shared",
        skill_evidence=(
            "Observed 2026-10-18: cursor-agent 2026.10.14 started outside every "
            "project listed a user skill from $HOME/.agents/skills."
        ),
    ),
}


def personal_agents_for_harness(harness_id: str) -> HarnessPersonalAgents:
    """Return one harness family's fact; an unknown id is a contract error."""
    try:
        return HARNESS_PERSONAL_AGENTS[harness_id]
    except KeyError:
        raise KeyError(
            f"no personal agent discovery recorded for harness {harness_id!r}; "
            "add it to yoke_contracts.harness_personal_agents.HARNESS_PERSONAL_AGENTS"
        ) from None


__all__ = (
    "AGENT_PREFIX",
    "HARNESS_PERSONAL_AGENTS",
    "HarnessPersonalAgents",
    "SHARED_SKILLS_DIR",
    "SkillPlacement",
    "YOKE_SKILL_NAME",
    "YOKE_SKILL_SOURCE",
    "personal_agents_for_harness",
)
