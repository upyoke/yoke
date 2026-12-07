"""Install the ``yoke`` skill and Yoke's named agents once per machine.

Facts come from :mod:`yoke_contracts.harness_personal_agents`; content comes
from the install-bundle tree this engine ships
(:func:`yoke_contracts.agent_rules_pointer.shipped_tree_root`), so a checkout
needs no Yoke files for ``/yoke`` or a named agent to work.

* The skill is copied into ``~/.agents/skills/yoke`` when Codex or Cursor is
  installed, and into a real folder ``~/.claude/skills/yoke`` when Claude
  Code is.
* Each harness gets its named agents in ``agents/`` under its home. Each
  agent carries the rules pointer line.

Both copies name docs and agent references as absolute paths in the shipped
tree (:func:`yoke_contracts.shipped_tree_paths.rewrite_tree_paths`), so they
read them without project files. The paths change when a release updates;
setup, doctor's harness-setup fix and every session-start hook rewrite them.

Yoke checks, writes and records each path under the harness settings ledger
lock. Uninstall uses those records. A busy lock requires retrying, and a failed
save names the paths left without a record.
The ``yoke-*`` agent files and the ``yoke`` skill folder are always Yoke's: a
matching copy is recorded, and anything else there is moved to
``<harness home>/yoke-backups/<UTC time>/<name>``, outside every folder a
harness loads, before Yoke's copy is written; ``backups`` names each one. An agent this release no longer ships is removed, unless a person
replaced it; their file stays and its record is dropped.
A harness whose home is absent is skipped; its home is never created.
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, Iterable, List, Mapping, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.agent_rules_pointer import (
    RULES_RELATIVE_PATH,
    rules_pointer_line,
    shipped_tree_root,
)
from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness
from yoke_contracts.harness_personal_agents import (
    AGENT_PREFIX,
    HARNESS_PERSONAL_AGENTS,
    YOKE_SKILL_SOURCE,
    HarnessPersonalAgents,
    personal_agents_for_harness,
)
from yoke_contracts.platform_links import is_link
from yoke_contracts.shipped_tree_paths import rewrite_tree_paths
from yoke_contracts.skill_agents_ownership import replaced_by_user

NOT_SHIPPED = "skill_agents_not_shipped"
BACKUP_FOLDER = "yoke-backups"
RECOVERY_NOT_SHIPPED = "reinstall Yoke, then run `yoke setup` again"

_TOML_BODY = 'developer_instructions = """\n'
_JUNK_NAMES = frozenset({"__pycache__", ".DS_Store"})


@dataclass
class SkillAgentsResult:
    """What one install pass did; ``reason`` is set when anything refused."""

    lines: List[str] = field(default_factory=list)
    reason: str = ""
    recovery: str = ""
    refused: List[str] = field(default_factory=list)
    backups: List[str] = field(default_factory=list)

    @property
    def warning(self) -> str:
        if not self.reason:
            return ""
        return (
            f"yoke skill and named agents not fully installed: {self.reason}: "
            f"{'; '.join(self.refused)}; {self.recovery}"
        )

    @property
    def save_failed(self) -> bool:
        return any(line.startswith(ledger.SAVE_FAILED) for line in self.refused)

    def not_tried(self, path: Path) -> None:
        self.refuse(ledger.SAVE_FAILED, ledger.RETRY_INSTALL,
                    f"{path}: not tried after an earlier failure")

    def to_json(self) -> dict:
        return {
            "lines": self.lines,
            "reason": self.reason,
            "recovery": self.recovery,
            "refused": self.refused,
            "backups": self.backups,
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
    return personal_agents_for_harness(harness_id).skill_folder(_home(environ))


def agents_dir(harness_id: str, environ: Optional[Mapping[str, str]] = None) -> Path:
    return machine_hooks_for_harness(harness_id).home_path(environ) / "agents"


def _skill_bytes(path: Path, tree: Path) -> bytes:
    data = path.read_bytes()
    if path.suffix != ".md":
        return data
    return rewrite_tree_paths(data.decode("utf-8"), tree).encode("utf-8")


def skill_files(tree: Path) -> Dict[str, bytes]:
    """The installed skill tree, keyed by POSIX-relative path.

    Markdown pages carry their docs links rewritten into *tree*; every other
    file is the shipped bytes.
    """
    root = tree / YOKE_SKILL_SOURCE
    return {
        path.relative_to(root).as_posix(): _skill_bytes(path, tree)
        for path in sorted(root.rglob("*"))
        if path.is_file() and not _JUNK_NAMES & set(path.relative_to(root).parts)
        and path.suffix not in (".pyc", ".pyo")
    }


def render_agent(text: str, fact: HarnessPersonalAgents, tree: Path) -> str:
    """One shipped agent with tree paths and the rules pointer line."""
    text = rewrite_tree_paths(text, tree)
    root = tree.as_posix()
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


def _tree_matches(folder: Path, files: Mapping[str, bytes]) -> bool:
    try:
        if is_link(folder) or not folder.is_dir():
            return False
        present = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        return present == set(files) and all(
            (folder / rel).read_bytes() == data for rel, data in files.items()
        )
    except OSError:
        return False


def _file_matches(path: Path, text: str) -> bool:
    try:
        return path.is_file() and not is_link(path) and path.read_bytes() == text.encode("utf-8")
    except (OSError, UnicodeError):
        return False


def _backup_root(path: Path) -> Path:
    """``<harness home>/yoke-backups``: beside ``agents``/``skills``, never in them."""
    return path.parent.parent / BACKUP_FOLDER


def backup_notes(harness_id: str, environ: Optional[Mapping[str, str]] = None) -> List[str]:
    """Each earlier file Yoke moved aside for *harness_id*, so doctor keeps naming it."""
    roots = {_backup_root(agents_dir(harness_id, environ) / "x"), _backup_root(skill_folder(harness_id, environ))}
    found = sorted(kept for root in roots if root.is_dir() for kept in root.glob("*/*"))
    return [f"your earlier {kept.name} is kept at {kept}" for kept in found]


def _install(path, content, current, result, label, update_folder=None) -> bool:
    def set_aside(existing: Path) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup = _backup_root(existing) / stamp / existing.name
        backup.parent.mkdir(parents=True)
        os.replace(existing, backup)
        result.backups.append(f"{existing} moved aside to {backup}")

    try:
        return ledger.install_path(path, content, current, update_folder=update_folder, take_over=set_aside)
    except ledger.InstallPathError as exc:
        result.refuse(exc.reason, ledger.RETRY_INSTALL, str(exc))
    except (OSError, ValueError) as exc:
        result.refuse(ledger.INSTALL_FAILED, ledger.RETRY_INSTALL, f"could not install {label} at {path} ({exc})")
    return False


def _install_skill(folder: Path, files: Mapping[str, bytes], result: SkillAgentsResult) -> None:
    if _install(folder, files, lambda: _tree_matches(folder, files), result,
                "the yoke skill", lambda: shutil.rmtree(folder)):
        result.lines.append(f"yoke skill: installed {folder}")


def _install_agents(harness_id: str, files: Mapping[str, str], result: SkillAgentsResult, environ) -> None:
    folder = agents_dir(harness_id, environ)
    written = 0
    for name, text in files.items():
        target = folder / name
        if result.save_failed:
            if not _file_matches(target, text):
                result.not_tried(target)
        elif _install(target, text.encode("utf-8"), lambda: _file_matches(target, text),
                      result, "that named agent"):
            written += 1
    if not result.save_failed:
        try:
            _remove_retired(harness_id, folder, files, result)
        except (OSError, ValueError) as exc:
            failure = ledger.InstallPathError(
                ledger.CLEANUP_FAILED, f"could not remove retired agents in {folder} ({exc})",
            )
            result.refuse(failure.reason, ledger.RETRY_INSTALL, str(failure))
    if written:
        result.lines.append(f"{harness_id}: installed {written} named agents in {folder}")


def _retired(entries, folder: Path, files: Mapping[str, str], suffix: str) -> list:
    """Recorded agents in *folder* that this release no longer ships."""
    paths = ((e, Path(str(e.get("file")))) for e in entries if e.get("kind") == "created_file")
    return [e for e, p in paths if p.parent == folder and p.name.startswith(AGENT_PREFIX)
            and p.name.endswith(suffix) and p.name not in files]


def _remove_retired(harness_id: str, folder: Path, files: Mapping[str, str], result: SkillAgentsResult) -> None:
    """Remove agents Yoke installed that this release no longer ships."""
    suffix = personal_agents_for_harness(harness_id).suffix
    if not _retired(ledger.read(), folder, files, suffix):
        return  # nothing retired: no lock, so another install never fails this pass
    with ledger.mutation() as entries:
        retired = _retired(entries, folder, files, suffix)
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
    folders = iter(dict.fromkeys(skill_folder(h, environ) for h in installed))
    for folder in folders:
        _install_skill(folder, skill, result)
        if result.save_failed:
            break
    for skipped in folders:
        if not _tree_matches(skipped, skill):
            result.not_tried(skipped)
    for harness_id in installed:
        _install_agents(harness_id, agents[harness_id], result, environ)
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
    "NOT_SHIPPED",
    "SkillAgentsResult",
    "backup_notes",
    "agent_files",
    "agents_dir",
    "ensure_skill_and_agents",
    "render_agent",
    "skill_and_agents_ready",
    "skill_files",
    "skill_folder",
]
