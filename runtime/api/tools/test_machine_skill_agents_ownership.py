"""A user's replacement for an installed agent or skill is never lost.

Yoke always owns its ``yoke-*`` agent paths and the ``yoke`` skill folder:
repair moves anything else there aside to a named backup and installs Yoke's
copy. Retired-agent cleanup and uninstall keep content that is not Yoke's.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_install_path import content_digest, is_recorded
from yoke_contracts import machine_skill_agents_install as install
from yoke_contracts.harness_personal_agents import HARNESS_PERSONAL_AGENTS
from yoke_contracts.harness_settings_revert import revert_recorded

MINE = "---\nname: mine\n---\n\nwritten by the user\n"


@pytest.fixture()
def env(tmp_path: Path) -> dict[str, str]:
    home = tmp_path / "home"
    for name in (".claude", ".codex", ".cursor"):
        (home / name).mkdir(parents=True)
    values = {"HOME": str(home), "CODEX_HOME": str(home / ".codex")}
    assert not install.ensure_skill_and_agents(values).reason
    return values


def _agents(env: dict[str, str]) -> list[Path]:
    return [
        next(install.agents_dir(harness, env).glob("yoke-engineer.*"))
        for harness in HARNESS_PERSONAL_AGENTS
    ]


def _skills(env: dict[str, str]) -> list[Path]:
    return sorted({install.skill_folder(h, env) for h in HARNESS_PERSONAL_AGENTS})


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.parent.glob(f"yoke-backups/*/{path.name}"))


def _replace(env: dict[str, str]) -> list[Path]:
    """Replace one agent per harness and each skill folder; return the files."""
    files = _agents(env)
    for agent in files:
        agent.unlink()
    for folder in _skills(env):
        shutil.rmtree(folder)
        folder.mkdir()
        files.append(folder / "SKILL.md")
    for path in files:
        path.write_text(MINE, encoding="utf-8")
    return files


def test_repair_backs_up_every_replacement_and_names_it(env) -> None:
    _replace(env)

    result = install.ensure_skill_and_agents(env)

    assert not result.reason
    for path in [*_agents(env), *_skills(env)]:
        [backup] = _backups(path)
        kept = backup / "SKILL.md" if backup.is_dir() else backup
        assert kept.read_text(encoding="utf-8") == MINE
        assert any(f"{path} moved aside to {backup}" == line for line in result.backups)
    for harness in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness, env) == (True, "")


def test_moving_the_replacements_aside_lets_repair_finish(env) -> None:
    for path in _replace(env):
        path.unlink()

    assert not install.ensure_skill_and_agents(env).reason
    for harness in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness, env) == (True, "")


def test_uninstall_keeps_replacements_without_a_repair_first(env) -> None:
    files = _replace(env)

    lines, failures = revert_recorded()

    assert failures == []
    assert [path.read_text(encoding="utf-8") for path in files] == [MINE] * len(files)
    for path in [*_agents(env), *_skills(env)]:
        assert any(line.startswith(f"kept {path}") for line in lines), path
    assert not (install.agents_dir("codex", env) / "yoke-tester.toml").exists()


def test_cleanup_of_a_retired_agent_keeps_a_replacement(env) -> None:
    folder = install.agents_dir("claude-code", env)
    mine, yokes = folder / "yoke-retired-mine.md", folder / "yoke-retired.md"
    mine.write_text(MINE, encoding="utf-8")
    yokes.write_bytes((folder / "yoke-engineer.md").read_bytes())
    for path in (mine, yokes):
        ledger.record(ledger.created_file_entry(path))

    install.ensure_skill_and_agents(env)

    assert mine.read_text(encoding="utf-8") == MINE
    assert not yokes.exists()
    assert not is_recorded(ledger.created_file_entry(mine))
    assert not is_recorded(ledger.created_file_entry(yokes))


def test_cleanup_of_a_retired_agent_keeps_an_edited_copy(env) -> None:
    folder = install.agents_dir("claude-code", env)
    edited = folder / "yoke-retired.md"
    shipped = (folder / "yoke-engineer.md").read_bytes()
    edited.write_bytes(shipped)
    ledger.record({**ledger.created_file_entry(edited), "sha256": content_digest(shipped)})
    edited.write_bytes(shipped + b"\nmy own line\n")

    install.ensure_skill_and_agents(env)

    assert edited.read_bytes() == shipped + b"\nmy own line\n"
    assert not is_recorded(ledger.created_file_entry(edited))


@pytest.mark.posix_only(reason="POSIX file modes make a file unreadable")
def test_cleanup_of_a_retired_agent_keeps_an_unreadable_copy(env) -> None:
    folder = install.agents_dir("claude-code", env)
    unreadable = folder / "yoke-retired.md"
    shipped = (folder / "yoke-engineer.md").read_bytes()
    unreadable.write_bytes(shipped)
    ledger.record({**ledger.created_file_entry(unreadable), "sha256": content_digest(shipped)})
    unreadable.chmod(0)
    try:
        if os.access(unreadable, os.R_OK):
            pytest.skip("this user can read a mode-0 file")
        install.ensure_skill_and_agents(env)
        assert unreadable.exists()
    finally:
        unreadable.chmod(0o644)
    assert unreadable.read_bytes() == shipped


@pytest.mark.posix_only(reason="creating symlinks on Windows needs a privilege")
def test_links_at_yoke_paths_are_moved_aside_and_their_targets_kept(env, tmp_path: Path) -> None:
    own = tmp_path / "dotfiles"
    own.mkdir()
    own_agent, own_skill = own / "agent.md", own / "skill"
    agent, skill = _agents(env)[0], install.skill_folder("claude-code", env)
    own_agent.write_bytes(agent.read_bytes() + b"my change\n")
    shutil.copytree(skill, own_skill)
    kept_agent = own_agent.read_bytes()
    agent.unlink()
    agent.symlink_to(own_agent)
    shutil.rmtree(skill)
    skill.symlink_to(own_skill, target_is_directory=True)

    assert not install.ensure_skill_and_agents(env).reason
    [agent_backup], [skill_backup] = _backups(agent), _backups(skill)
    assert agent_backup.is_symlink() and skill_backup.is_symlink()
    assert not agent.is_symlink() and not skill.is_symlink()
    assert revert_recorded()[1] == []

    assert own_agent.read_bytes() == kept_agent and (own_skill / "SKILL.md").is_file()


def test_a_user_folder_without_a_skill_file_is_backed_up_whole(env) -> None:
    folder = install.skill_folder("claude-code", env)
    shutil.rmtree(folder)
    folder.mkdir()
    (folder / "notes.md").write_text(MINE, encoding="utf-8")

    assert not install.ensure_skill_and_agents(env).reason
    [backup] = _backups(folder)
    assert revert_recorded()[1] == []
    assert (backup / "notes.md").read_text(encoding="utf-8") == MINE


def test_damaged_yoke_content_is_restored_and_a_later_change_kept_by_uninstall(env) -> None:
    for agent in _agents(env):
        with agent.open("a", encoding="utf-8") as handle:
            handle.write("\n# edited\n")
    for folder in _skills(env):
        (folder / "SKILL.md").unlink()

    assert not install.ensure_skill_and_agents(env).reason
    for harness in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness, env) == (True, "")

    changed, *untouched = _skills(env)
    (changed / "SKILL.md").unlink()
    lines, failures = revert_recorded()
    assert failures == []
    assert f"kept {changed}: it was changed after Yoke wrote it" in lines
    assert changed.is_dir() and not any(folder.exists() for folder in untouched)
    for harness in HARNESS_PERSONAL_AGENTS:
        assert not install.agents_dir(harness, env).exists()


def test_setup_summary_names_each_backup(env) -> None:
    from yoke_cli.config import onboard_skill_agents

    _replace(env)
    result = install.ensure_skill_and_agents(env)
    summary = "\n".join(onboard_skill_agents.summary_lines(result.to_json()))

    for path in [*_agents(env), *_skills(env)]:
        [backup] = _backups(path)
        assert f"{path} moved aside to {backup}" in summary
