"""A user's replacement for an installed agent or skill is never lost.

The ledger still records a path after its file is deleted by hand, so a
recorded path alone does not make the file there Yoke's. Repair, retired-agent
cleanup and uninstall all keep content that is not Yoke's.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from yoke_contracts import harness_settings_ledger as ledger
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


def test_repair_keeps_every_replacement_and_names_it(env) -> None:
    files = _replace(env)

    result = install.ensure_skill_and_agents(env)

    assert [path.read_text(encoding="utf-8") for path in files] == [MINE] * len(files)
    assert result.reason == install.NOT_OWNED
    assert "harness-setup --fix" in result.warning
    for path in [*_agents(env), *_skills(env)]:
        assert str(path) in result.warning
    for harness in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness, env)[0] is False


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
    recorded = ledger.read()
    assert ledger.created_file_entry(mine) not in recorded
    assert ledger.created_file_entry(yokes) not in recorded


@pytest.mark.skipif(os.name == "nt", reason="creating symlinks needs a privilege")
def test_links_the_user_put_in_place_are_kept(env, tmp_path: Path) -> None:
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

    assert install.ensure_skill_and_agents(env).reason == install.NOT_OWNED
    assert revert_recorded()[1] == []

    assert agent.is_symlink() and own_agent.read_bytes() == kept_agent
    assert skill.is_symlink() and (own_skill / "SKILL.md").is_file()


def test_a_user_folder_without_a_skill_file_is_kept(env) -> None:
    folder = install.skill_folder("claude-code", env)
    shutil.rmtree(folder)
    folder.mkdir()
    (folder / "notes.md").write_text(MINE, encoding="utf-8")

    assert install.ensure_skill_and_agents(env).reason == install.NOT_OWNED
    assert revert_recorded()[1] == []
    assert (folder / "notes.md").read_text(encoding="utf-8") == MINE


def test_damaged_yoke_content_is_still_restored_and_removed(env) -> None:
    for agent in _agents(env):
        with agent.open("a", encoding="utf-8") as handle:
            handle.write("\n# edited\n")
    for folder in _skills(env):
        (folder / "SKILL.md").unlink()

    assert not install.ensure_skill_and_agents(env).reason
    for harness in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness, env) == (True, "")

    (_skills(env)[0] / "SKILL.md").unlink()
    assert revert_recorded()[1] == []
    assert not any(folder.exists() for folder in _skills(env))
    for harness in HARNESS_PERSONAL_AGENTS:
        assert not install.agents_dir(harness, env).exists()


def test_setup_summary_names_each_refused_path_and_the_recovery(env) -> None:
    from yoke_cli.config import onboard_skill_agents

    _replace(env)
    result = install.ensure_skill_and_agents(env)
    summary = "\n".join(onboard_skill_agents.summary_lines(result.to_json()))

    assert install.NOT_OWNED in summary and install.RECOVERY_NOT_OWNED in summary
    for path in [*_agents(env), *_skills(env)]:
        assert str(path) in summary
