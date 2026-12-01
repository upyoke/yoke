"""Install the user-level ``yoke-global`` skill for every installed harness.

Facts come from :mod:`yoke_contracts.harness_global_skill`: one shared folder
``~/.agents/skills/yoke-global`` that Codex and Cursor read, plus a copy of
the same skill file for each ``copy`` harness (Claude Code). A harness whose
home folder is absent is not installed; the installer names it and never
creates its home.

The Claude placement is a real folder, never a link: a native Windows SSH
session runs under Redirection Guard and does not follow a directory junction
its user created (WinError 448, untrusted mount point), so Claude started
there could not see a linked skill. Every install rewrites a copy whose text
differs from the shipped skill, so refresh keeps both placements current.

Each folder is checked, written and recorded under the harness settings ledger
lock. A failed save names paths left without a record. Uninstall uses the
records to remove the folders. Parent folders the install had to create
(``~/.agents``, ``~/.agents/skills``, ``~/.claude/skills``) are recorded as
``created_parent_dir`` and removed only while empty. A folder or link already
present that Yoke did not record is never overwritten: install refuses with
``global_skill_path_not_owned``, the path and the recovery step. A link Yoke
recorded is replaced by the copy without following it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import List, Mapping, Optional

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_global_skill import (
    HARNESS_GLOBAL_SKILLS,
    copy_path,
    shared_skill_dir,
)
from yoke_contracts.harness_machine_hooks import machine_hooks_for_harness
from yoke_contracts.platform_links import is_link, remove_link

SKILL_FILE = "SKILL.md"
NOT_OWNED = "global_skill_path_not_owned"
NO_HARNESS = "no_harness_installed"


@dataclass
class GlobalSkillResult:
    """What one install pass did; ``reason`` is set when it refused."""

    lines: List[str] = field(default_factory=list)
    reason: str = ""
    recovery: str = ""

    @property
    def refused(self) -> bool:
        return bool(self.reason) and self.reason != NO_HARNESS

    @property
    def warning(self) -> str:
        """The refusal as one line; empty unless the install refused."""
        if not self.refused:
            return ""
        return f"yoke-global skill not installed: {self.reason}: {self.recovery}"

    def to_json(self) -> dict:
        return {"lines": self.lines, "reason": self.reason, "recovery": self.recovery}


def skill_text() -> str:
    """The shipped skill body, the one source every placement serves."""
    return (
        resources.files("yoke_contracts")
        .joinpath("global_skill", SKILL_FILE)
        .read_text(encoding="utf-8")
    )


def user_home(environ: Optional[Mapping[str, str]] = None) -> Path:
    """The home folder the shared skill folder and copy harnesses live in."""
    env = os.environ if environ is None else environ
    return Path(env.get("HOME") or str(Path.home()))


def ensure_global_skill(
    environ: Optional[Mapping[str, str]] = None,
) -> GlobalSkillResult:
    """Install or refresh the skill; never raises for an expected refusal.

    A harness counts as installed when its home exists, resolved by
    :meth:`HarnessMachineHooks.home_path` (``CODEX_HOME`` included), the same
    rule the machine-wide hooks use.
    """
    home = user_home(environ)
    result = GlobalSkillResult()
    installed = [
        h
        for h in HARNESS_GLOBAL_SKILLS
        if machine_hooks_for_harness(h).home_path(environ).is_dir()
    ]
    if not installed:
        result.reason = NO_HARNESS
        result.lines.append(
            "yoke-global skill: no Claude Code, Codex or Cursor home folder "
            "found; nothing installed. Run `yoke setup` again after installing one."
        )
        return result
    text = skill_text()
    shared = shared_skill_dir(home)
    if not _install_folder(shared, text, result):
        return result
    for harness_id in HARNESS_GLOBAL_SKILLS:
        if harness_id not in installed:
            result.lines.append(f"{harness_id}: not installed; skipped")
            continue
        if HARNESS_GLOBAL_SKILLS[harness_id].placement == "shared":
            result.lines.append(f"{harness_id}: reads {shared}")
            continue
        copy = copy_path(harness_id, home)
        if not _install_folder(copy, text, result):
            return result
        result.lines.append(f"{harness_id}: reads its copy at {copy}")
    return result


def global_skill_ready(
    harness_id: str, environ: Optional[Mapping[str, str]] = None
) -> tuple[bool, str]:
    """Whether *harness_id* discovers the current skill; detail names the gap."""
    home = user_home(environ)
    folders = [shared_skill_dir(home)]
    if HARNESS_GLOBAL_SKILLS[harness_id].placement == "copy":
        folders.append(copy_path(harness_id, home))
    text = skill_text()
    for folder in folders:
        if not _is_current(folder, text):
            return False, f"global_skill_missing: {folder / SKILL_FILE}"
    return True, ""


def _is_current(folder: Path, text: str) -> bool:
    """A real folder (checked before any traversal) holding the shipped text."""
    target = folder / SKILL_FILE
    try:
        return (not is_link(folder) and target.is_file()
                and target.read_text(encoding="utf-8") == text)
    except (OSError, UnicodeError):
        return False


def _install_folder(folder: Path, text: str, result: GlobalSkillResult) -> bool:
    content = text.encode("utf-8")

    def update() -> bool:
        if is_link(folder):
            remove_link(folder)
            return False
        (folder / SKILL_FILE).write_bytes(content)
        return True

    try:
        ledger.install_path(
            folder, {SKILL_FILE: content}, lambda: _is_current(folder, text),
            update_folder=update, record_matching=True,
        )
    except ledger.UnownedPath:
        return _refuse(folder, result)
    except ledger.InstallPathError as exc:
        if exc.reason == ledger.INSTALL_FAILED and _is_current(folder, text):
            result.lines.append(str(exc))
            return True
        result.reason, result.recovery = exc.reason, str(exc)
        result.lines.append(result.warning)
        return False
    return True


def _refuse(path: Path, result: GlobalSkillResult) -> bool:
    result.reason = NOT_OWNED
    result.recovery = (
        f"{path} already exists and Yoke did not create it. Move it aside, "
        "then run `yoke doctor run --only harness-setup --fix`; it works "
        "outside a project."
    )
    result.lines.append(result.warning)
    return False


__all__ = [
    "GlobalSkillResult",
    "NOT_OWNED",
    "NO_HARNESS",
    "ensure_global_skill",
    "global_skill_ready",
    "skill_text",
]
