"""Install the ``yoke`` skill and Yoke's named agents once per machine.

Facts come from :mod:`yoke_contracts.harness_personal_agents`; content comes
from the install-bundle tree this engine ships
(:func:`yoke_contracts.agent_rules_pointer.shipped_tree_root`), so a checkout
needs no Yoke files for ``/yoke`` or a named agent to work.

* The skill is copied byte for byte into ``~/.agents/skills/yoke`` when Codex
  or Cursor is installed, and into a real folder ``~/.claude/skills/yoke``
  when Claude Code is: the same placements as ``yoke-global``.
* Each harness gets its named agents in ``agents/`` under its home. Each
  agent carries the rules pointer line, and its ``.yoke/docs/`` and
  ``.claude/agents/references/`` paths point into the shipped tree, so it
  reads them without project files. The paths change when a release
  updates; setup, doctor's harness-setup fix and every session-start hook
  rewrite them.

Every folder and file Yoke writes is recorded in the harness settings ledger
(skill folders as ``created_dir``, agent files as ``created_file``, folders it
had to create as ``created_parent_dir``), so ``yoke uninstall`` removes them.
A path is Yoke's only while it is recorded and still holds Yoke's content
(:mod:`yoke_contracts.skill_agents_ownership`). Anything else is never
overwritten: the result names ``skill_agents_path_not_owned``, the path and
the recovery. An agent this release no longer ships is removed, unless a
person replaced it; their file stays and its record is dropped.
A harness whose home is absent is skipped; its home is never created.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Mapping, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.agent_rules_pointer import (
    RULES_RELATIVE_PATH,
    rules_pointer_line,
    shipped_tree_root,
)
from yoke_contracts.filesystem_safety import atomic_replace_bytes
from yoke_contracts.harness_global_skill import (
    SHARED_SKILLS_DIR,
    global_skill_for_harness,
)
from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness
from yoke_contracts.harness_personal_agents import (
    AGENT_PREFIX,
    HARNESS_PERSONAL_AGENTS,
    YOKE_SKILL_NAME,
    YOKE_SKILL_SOURCE,
    HarnessPersonalAgents,
    personal_agents_for_harness,
)
from yoke_contracts.platform_links import is_link
from yoke_contracts.skill_agents_ownership import replaced_by_user

NOT_OWNED = "skill_agents_path_not_owned"
NOT_SHIPPED = "skill_agents_not_shipped"
RECOVERY_NOT_OWNED = (
    "move each named path aside, then run `yoke doctor run --only "
    "harness-setup --fix`; it works outside a project"
)
RECOVERY_NOT_SHIPPED = "reinstall Yoke, then run `yoke setup` again"

#: Project-relative paths in agent bodies and the tree folder each names.
TREE_REFERENCES = (
    (".claude/agents/references/", "runtime/harness/claude/agents/references/"),
    (".yoke/docs/", "docs/public/"),
)
_TOML_BODY = 'developer_instructions = """\n'
_JUNK_NAMES = frozenset({"__pycache__", ".DS_Store"})


@dataclass
class SkillAgentsResult:
    """What one install pass did; ``reason`` is set when anything refused."""

    lines: List[str] = field(default_factory=list)
    reason: str = ""
    recovery: str = ""
    refused: List[str] = field(default_factory=list)

    @property
    def warning(self) -> str:
        if not self.reason:
            return ""
        return (
            f"yoke skill and named agents not fully installed: {self.reason}: "
            f"{'; '.join(self.refused)}; {self.recovery}"
        )

    def to_json(self) -> dict:
        return {
            "lines": self.lines,
            "reason": self.reason,
            "recovery": self.recovery,
            "refused": self.refused,
        }

    def refuse(self, reason: str, recovery: str, line: str) -> None:
        self.reason = self.reason or reason
        self.recovery = self.recovery or recovery
        self.refused.append(line)
        self.lines.append(line)


def _home(environ: Optional[Mapping[str, str]]) -> Path:
    env = os.environ if environ is None else environ
    return Path(env.get("HOME") or str(Path.home()))


def skill_folder(harness_id: str, environ: Optional[Mapping[str, str]] = None) -> Path:
    """The folder *harness_id* reads the ``yoke`` skill from."""
    home = _home(environ)
    fact = global_skill_for_harness(harness_id)
    if fact.placement == "shared":
        return home / SHARED_SKILLS_DIR / YOKE_SKILL_NAME
    return home / fact.user_skills_dir.removeprefix("~/") / YOKE_SKILL_NAME


def agents_dir(harness_id: str, environ: Optional[Mapping[str, str]] = None) -> Path:
    return machine_hooks_for_harness(harness_id).home_path(environ) / "agents"


def skill_files(tree: Path) -> Dict[str, bytes]:
    """The shipped skill tree, keyed by POSIX-relative path."""
    root = tree / YOKE_SKILL_SOURCE
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and not _JUNK_NAMES & set(path.relative_to(root).parts)
        and path.suffix not in (".pyc", ".pyo")
    }


def render_agent(text: str, fact: HarnessPersonalAgents, tree: Path) -> str:
    """One shipped agent with tree paths and the rules pointer line."""
    root = tree.as_posix()
    for project_path, tree_path in TREE_REFERENCES:
        text = text.replace(project_path, f"{root}/{tree_path}")
    pointer = rules_pointer_line(PurePosixPath(f"{root}/{RULES_RELATIVE_PATH}"))
    if fact.format == "codex_toml":
        head, marker, body = text.partition(_TOML_BODY)
        if not marker:
            raise ValueError(f"no {_TOML_BODY.strip()!r} line")
        return f"{head}{marker}{pointer}\n\n{body}"
    if not text.startswith("---\n") or "\n---\n" not in text[3:]:
        raise ValueError("no frontmatter block")
    end = text.index("\n---\n", 3) + len("\n---\n")
    return f"{text[:end]}\n{pointer}\n{text[end:]}"


def agent_files(harness_id: str, tree: Path) -> Dict[str, str]:
    """Rendered named agents for *harness_id*, keyed by file name."""
    fact = personal_agents_for_harness(harness_id)
    source = tree / fact.bundle_source
    files: Dict[str, str] = {}
    for path in sorted(source.glob(f"{AGENT_PREFIX}*{fact.suffix}")):
        try:
            files[path.name] = render_agent(path.read_text(encoding="utf-8"), fact, tree)
        except ValueError as exc:
            raise ValueError(f"shipped agent {path} is malformed: {exc}") from None
    if not files:
        raise ValueError(f"no named agents shipped in {source}")
    return files


def _installed(environ: Optional[Mapping[str, str]], harnesses: Optional[Iterable[str]]) -> List[str]:
    wanted = HARNESS_PERSONAL_AGENTS if harnesses is None else list(harnesses)
    return [
        h for h in HARNESS_PERSONAL_AGENTS
        if h in wanted and machine_hooks_for_harness(h).home_path(environ).is_dir()
    ]


def _recorded() -> List[dict]:
    try:
        return ledger.read()
    except (OSError, ValueError):
        return []


def _tree_matches(folder: Path, files: Mapping[str, bytes]) -> bool:
    if is_link(folder) or not folder.is_dir():
        return False
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
    if present != set(files):
        return False
    return all((folder / rel).read_bytes() == data for rel, data in files.items())


def _file_matches(path: Path, text: str) -> bool:
    try:
        return path.is_file() and not is_link(path) and path.read_text(encoding="utf-8") == text
    except (OSError, UnicodeError):
        return False


def _missing_parents(path: Path) -> List[Path]:
    missing: List[Path] = []
    for parent in path.parents:
        if parent.exists() or parent.is_symlink():
            break
        missing.append(parent)
    return missing


def _record(result: SkillAgentsResult, entries: List[dict]) -> None:
    for entry in entries:
        problem = ledger.record(entry)
        if problem:
            result.lines.append(problem)


def _install_skill(folder: Path, files: Mapping[str, bytes], owned: List[dict], result: SkillAgentsResult) -> None:
    if _tree_matches(folder, files):
        return
    if os.path.lexists(folder) and (
        ledger.created_dir_entry(folder) not in owned or replaced_by_user(folder)
    ):
        result.refuse(NOT_OWNED, RECOVERY_NOT_OWNED, f"{folder} is not Yoke's; the yoke skill is not installed there")
        return
    if folder.is_dir():
        shutil.rmtree(folder)
    parents = _missing_parents(folder)
    for rel, data in files.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_replace_bytes(target, data)
    _record(result, [ledger.created_dir_entry(folder)] + [ledger.created_parent_dir_entry(p) for p in parents])
    result.lines.append(f"yoke skill: installed {folder}")


def _install_agents(harness_id: str, files: Mapping[str, str], owned: List[dict], result: SkillAgentsResult, environ) -> None:
    folder = agents_dir(harness_id, environ)
    parents = [folder, *_missing_parents(folder)] if not folder.exists() else []
    written: List[str] = []
    for name, text in files.items():
        target = folder / name
        if _file_matches(target, text):
            continue
        if os.path.lexists(target) and (
            ledger.created_file_entry(target) not in owned or replaced_by_user(target)
        ):
            result.refuse(NOT_OWNED, RECOVERY_NOT_OWNED, f"{target} is not Yoke's; that named agent is not installed")
            continue
        folder.mkdir(parents=True, exist_ok=True)
        atomic_replace_bytes(target, text.encode("utf-8"))
        written.append(name)
        _record(result, [ledger.created_file_entry(target)])
    _record(result, [ledger.created_parent_dir_entry(p) for p in parents if p.is_dir()])
    _remove_retired(harness_id, folder, files, result)
    if written:
        result.lines.append(f"{harness_id}: installed {len(written)} named agents in {folder}")


def _remove_retired(harness_id: str, folder: Path, files: Mapping[str, str], result: SkillAgentsResult) -> None:
    """Remove agents Yoke installed that this release no longer ships."""
    suffix = personal_agents_for_harness(harness_id).suffix
    with ledger.mutation() as entries:
        retired = [
            e for e in entries
            if e.get("kind") == "created_file" and Path(str(e.get("file"))).parent == folder
            and Path(str(e.get("file"))).name.startswith(AGENT_PREFIX)
            and Path(str(e.get("file"))).name.endswith(suffix)
            and Path(str(e.get("file"))).name not in files
        ]
        for entry in retired:
            target = Path(entry["file"])
            entries.remove(entry)
            if replaced_by_user(target):
                result.lines.append(f"{harness_id}: kept {target}: it no longer holds what Yoke installed")
                continue
            target.unlink(missing_ok=True)
            result.lines.append(f"{harness_id}: removed retired agent {target}")


def ensure_skill_and_agents(
    environ: Optional[Mapping[str, str]] = None,
    harnesses: Optional[Iterable[str]] = None,
) -> SkillAgentsResult:
    """Install or repair the skill and agents; never raises for an expected refusal."""
    result = SkillAgentsResult()
    installed = _installed(environ, harnesses)
    if not installed:
        result.lines.append("yoke skill and named agents: no Claude Code, Codex or Cursor home folder found; nothing installed")
        return result
    tree = shipped_tree_root()
    try:
        if tree is None:
            raise ValueError("this install carries no install-bundle tree")
        skill = skill_files(tree)
        agents = {h: agent_files(h, tree) for h in installed}
    except (OSError, ValueError) as exc:
        result.refuse(NOT_SHIPPED, RECOVERY_NOT_SHIPPED, f"yoke skill and named agents are not shipped with this Yoke: {exc}")
        return result
    owned = _recorded()
    for folder in dict.fromkeys(skill_folder(h, environ) for h in installed):
        _install_skill(folder, skill, owned, result)
    for harness_id in installed:
        _install_agents(harness_id, agents[harness_id], owned, result, environ)
    return result


def skill_and_agents_ready(
    harness_id: str, environ: Optional[Mapping[str, str]] = None
) -> tuple[bool, str]:
    """Whether *harness_id* has the current skill and agents; detail names the gap."""
    tree = shipped_tree_root()
    if tree is None:
        return False, f"{NOT_SHIPPED}: {RECOVERY_NOT_SHIPPED}"
    try:
        skill = skill_files(tree)
        agents = agent_files(harness_id, tree)
    except (OSError, ValueError) as exc:
        return False, f"{NOT_SHIPPED}: {exc}"
    folder = skill_folder(harness_id, environ)
    if not _tree_matches(folder, skill):
        return False, f"yoke_skill_missing: {folder}"
    for name, text in agents.items():
        target = agents_dir(harness_id, environ) / name
        if not _file_matches(target, text):
            return False, f"named_agent_missing: {target}"
    return True, ""


__all__ = [
    "NOT_OWNED",
    "NOT_SHIPPED",
    "SkillAgentsResult",
    "TREE_REFERENCES",
    "agent_files",
    "agents_dir",
    "ensure_skill_and_agents",
    "render_agent",
    "skill_and_agents_ready",
    "skill_files",
    "skill_folder",
]
