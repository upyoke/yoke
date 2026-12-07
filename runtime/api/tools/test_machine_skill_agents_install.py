"""The ``yoke`` skill and named agents install once per machine; uninstall removes them.

Content comes from the shipped install-bundle tree, so a checkout needs no
Yoke files. Every write is recorded in the harness settings ledger, so
``revert_recorded`` (what ``yoke uninstall`` runs) removes it. A path Yoke did
not write is never overwritten.
"""

from __future__ import annotations

import os
import re
import stat
import tomllib
from pathlib import Path

import pytest

from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_install_path import is_recorded
from yoke_contracts import machine_skill_agents_install as install
from yoke_contracts.agent_rules_pointer import RULES_RELATIVE_PATH, shipped_tree_root
from yoke_contracts.harness_personal_agents import (
    HARNESS_PERSONAL_AGENTS,
    personal_agents_for_harness,
)
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_contracts.shipped_tree_paths import rewrite_tree_paths


@pytest.fixture()
def home(tmp_path: Path) -> Path:
    root = tmp_path / "home"
    for name in (".claude", ".codex", ".cursor"):
        (root / name).mkdir(parents=True)
    return root


def _env(home: Path) -> dict[str, str]:
    return {"HOME": str(home), "CODEX_HOME": str(home / ".codex")}


def _tree() -> Path:
    tree = shipped_tree_root()
    assert tree is not None
    return tree


def test_install_places_skill_and_agents_for_every_harness(home: Path) -> None:
    result = install.ensure_skill_and_agents(_env(home))

    assert not result.reason, result.lines
    skill = install.skill_files(_tree())
    for folder in (home / ".agents/skills/yoke", home / ".claude/skills/yoke"):
        assert (folder / "SKILL.md").read_bytes() == skill["SKILL.md"]
        assert {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()} == set(skill)
    for harness_id, folder in (
        ("claude-code", home / ".claude/agents"),
        ("codex", home / ".codex/agents"),
        ("cursor", home / ".cursor/agents"),
    ):
        names = {p.name for p in folder.iterdir()}
        assert names == set(install.agent_files(harness_id, _tree()))
        assert install.skill_and_agents_ready(harness_id, _env(home)) == (True, "")


def _assert_tree_paths_resolve(text: str, where: Path) -> None:
    root = _tree().as_posix()
    refs = re.findall(rf"{re.escape(root)}/([\w./-]*[\w-])", text)
    for ref in refs:
        assert (_tree() / ref).exists(), (where, ref)


def test_agents_carry_the_rules_pointer_and_tree_paths(home: Path) -> None:
    install.ensure_skill_and_agents(_env(home))
    rules = f"{_tree().as_posix()}/{RULES_RELATIVE_PATH}"
    for harness_id in HARNESS_PERSONAL_AGENTS:
        folder = install.agents_dir(harness_id, _env(home))
        for path in folder.iterdir():
            text = path.read_text(encoding="utf-8")
            assert f"Yoke rules: read `{rules}`" in text, path
            assert "`docs/public/" not in text and "`.claude/agents/references/" not in text
            _assert_tree_paths_resolve(text, path)


def test_skill_pages_link_docs_in_the_shipped_tree(home: Path) -> None:
    install.ensure_skill_and_agents(_env(home))
    folder = home / ".claude/skills/yoke"
    linked = 0
    for page in folder.rglob("*.md"):
        text = page.read_text(encoding="utf-8")
        assert "../docs/public/" not in text, page
        linked += text.count(f"{_tree().as_posix()}/docs/public/")
        _assert_tree_paths_resolve(text, page)
    assert linked


def test_rewrite_tree_paths_points_only_tree_relative_docs_into_the_tree() -> None:
    tree = Path("/opt/tree")
    text = (
        "[a](../../../../docs/public/agents/rules.md#names) `docs/public/x.md` "
        "`.claude/agents/references/engineer/a.md` other/docs/public/keep.md"
    )
    assert rewrite_tree_paths(text, tree) == (
        "[a](/opt/tree/docs/public/agents/rules.md#names) `/opt/tree/docs/public/x.md` "
        "`/opt/tree/runtime/harness/claude/agents/references/engineer/a.md` "
        "other/docs/public/keep.md"
    )


def test_named_role_identity_is_kept(home: Path) -> None:
    install.ensure_skill_and_agents(_env(home))
    engineer = (home / ".claude/agents/yoke-engineer.md").read_text(encoding="utf-8")
    assert engineer.startswith("---\nname: yoke-engineer\n")
    assert "YOKE_HOOK_AGENT_TYPE=engineer" in engineer
    for path in (home / ".codex/agents").iterdir():
        document = tomllib.loads(path.read_text(encoding="utf-8"))
        assert document["name"] == path.stem
        assert document["developer_instructions"].startswith("Yoke rules: read `")


def test_second_install_is_a_no_op(home: Path) -> None:
    install.ensure_skill_and_agents(_env(home))
    before = ledger.read()
    result = install.ensure_skill_and_agents(_env(home))
    assert not result.reason and result.lines == [] and ledger.read() == before


def test_repair_rewrites_edited_files_and_drops_retired_agents(home: Path) -> None:
    install.ensure_skill_and_agents(_env(home))
    agent = home / ".codex/agents/yoke-engineer.toml"
    agent.write_text(agent.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    (home / ".agents/skills/yoke/stray.md").write_text("x", encoding="utf-8")
    retired = home / ".claude/agents/yoke-retired.md"
    retired.write_bytes((home / ".claude/agents/yoke-engineer.md").read_bytes())
    ledger.record(ledger.created_file_entry(retired))
    assert install.skill_and_agents_ready("codex", _env(home))[0] is False

    result = install.ensure_skill_and_agents(_env(home))

    assert not result.reason, result.lines
    assert agent.read_text(encoding="utf-8").startswith("# Generated")
    assert "# edited" not in agent.read_text(encoding="utf-8")
    assert not (home / ".agents/skills/yoke/stray.md").exists()
    assert not retired.exists()
    assert not is_recorded(ledger.created_file_entry(retired))
    for harness_id in HARNESS_PERSONAL_AGENTS:
        assert install.skill_and_agents_ready(harness_id, _env(home)) == (True, "")


def test_a_foreign_file_at_a_yoke_path_is_backed_up_and_replaced(home: Path) -> None:
    own_agent = home / ".claude/agents/yoke-engineer.md"
    own_agent.parent.mkdir(parents=True)
    own_agent.write_text("mine", encoding="utf-8")
    own_skill = home / ".agents/skills/yoke"
    own_skill.mkdir(parents=True)
    (own_skill / "SKILL.md").write_text("mine", encoding="utf-8")

    result = install.ensure_skill_and_agents(_env(home))

    assert not result.reason
    [agent_backup] = (home / ".claude").glob("yoke-backups/*/yoke-engineer.md")
    [skill_backup] = (home / ".agents").glob("yoke-backups/*/yoke")
    assert agent_backup.read_text(encoding="utf-8") == "mine"
    assert (skill_backup / "SKILL.md").read_text(encoding="utf-8") == "mine"
    assert own_agent.read_text(encoding="utf-8") != "mine"
    assert is_recorded(ledger.created_file_entry(own_agent))
    assert is_recorded(ledger.created_dir_entry(own_skill))
    assert any(str(agent_backup) in line for line in result.backups)
    assert (home / ".claude/agents/yoke-tester.md").is_file()
    assert (home / ".claude/skills/yoke/SKILL.md").is_file()


def test_uninstall_removes_everything_and_keeps_other_files(home: Path) -> None:
    mine = home / ".claude/agents/my-agent.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")
    install.ensure_skill_and_agents(_env(home))

    lines, failures = revert_recorded()

    assert failures == []
    assert not (home / ".agents").exists()
    assert not (home / ".claude/skills").exists()
    assert not (home / ".codex/agents").exists()
    assert not (home / ".cursor/agents").exists()
    assert [p.name for p in (home / ".claude/agents").iterdir()] == ["my-agent.md"]
    assert lines
    assert revert_recorded() == ([], [])


def test_absent_harness_home_is_skipped(home: Path) -> None:
    (home / ".cursor").rmdir()
    (home / ".codex").rmdir()
    install.ensure_skill_and_agents(_env(home))
    assert not (home / ".cursor").exists() and not (home / ".codex").exists()
    assert not (home / ".agents").exists()
    assert (home / ".claude/skills/yoke/SKILL.md").is_file()


def test_missing_shipped_tree_refuses_with_recovery(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(install, "shipped_tree_root", lambda: None)
    result = install.ensure_skill_and_agents(_env(home))
    assert result.reason == install.NOT_SHIPPED
    assert "reinstall Yoke" in result.warning
    assert not (home / ".claude/agents").exists()


def test_malformed_shipped_agent_is_named() -> None:
    fact = personal_agents_for_harness("codex")
    with pytest.raises(ValueError, match="developer_instructions"):
        install.render_agent('name = "x"\n', fact, Path("/tree"))
    with pytest.raises(ValueError, match="frontmatter"):
        install.render_agent("no frontmatter", personal_agents_for_harness("cursor"), Path("/tree"))


@pytest.mark.posix_only(reason="POSIX umask and mode bits")
def test_new_harness_files_are_not_writable_by_other_users(home, monkeypatch):
    from yoke_contracts.agent_rules_pointer import CLAUDE_PERSONAL_RULES_FILE
    from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
    from yoke_harness.hooks.machine_personal_files import ensure_personal_files

    env = _env(home)
    for key, path in {
        "HOME": home, "USERPROFILE": home,
        "YOKE_HOME": home / ".yoke", "YOKE_MACHINE_HOME": home / ".yoke",
        "XDG_CONFIG_HOME": home / "config", "XDG_CACHE_HOME": home / "cache",
    }.items():
        monkeypatch.setenv(key, str(path))
    claude = HARNESS_MACHINE_HOOKS["claude-code"]
    paths = [
        install.agents_dir("codex", env) / "yoke-engineer.toml",
        install.skill_folder("codex", env) / "SKILL.md",
        claude.home_path(env) / CLAUDE_PERSONAL_RULES_FILE,
    ]
    assert all(path.resolve().is_relative_to(home.resolve()) for path in paths)
    assert ledger.ledger_path().resolve().is_relative_to(home.parent.resolve())

    previous_umask = os.umask(0)
    try:
        assert not install.ensure_skill_and_agents(env, harnesses=["codex"]).warning
        assert not ensure_personal_files(claude, env)
    finally:
        os.umask(previous_umask)

    assert {path: stat.S_IMODE(path.stat().st_mode) for path in paths} == {
        path: 0o644 for path in paths
    }
