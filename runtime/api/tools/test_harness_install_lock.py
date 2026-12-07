"""Ownership checks, writes, and ledger failures for machine harness files."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pytest

from yoke_contracts import filesystem_safety
from yoke_contracts import harness_settings_ledger as ledger
from yoke_contracts.harness_install_path import is_recorded, recorded_entry
from yoke_contracts import machine_skill_agents_install as agents
from yoke_contracts.agent_rules_pointer import CLAUDE_PERSONAL_RULES_FILE
from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.harness_settings_revert import revert_recorded
from yoke_harness.hooks import machine_hooks, machine_personal_files as personal

CLAUDE = HARNESS_MACHINE_HOOKS["claude-code"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Pin every harness and machine path to fresh folders before installing."""
    home = tmp_path / "profile"
    paths = {
        "HOME": home,
        "USERPROFILE": home,
        "YOKE_HOME": home / ".yoke",
        "YOKE_MACHINE_HOME": home / ".yoke",
        "CODEX_HOME": home / ".codex",
        "CLAUDE_CONFIG_DIR": home / ".claude",
        "XDG_CONFIG_HOME": home / "config",
        "XDG_CACHE_HOME": home / "cache",
        "LOCALAPPDATA": home / "local",
        "APPDATA": home / "roaming",
    }
    for key, path in paths.items():
        assert path.resolve().is_relative_to(tmp_path.resolve())
        monkeypatch.setenv(key, str(path))
    for spec in HARNESS_MACHINE_HOOKS.values():
        assert spec.home_path().resolve().is_relative_to(home.resolve())
    assert ledger.ledger_path().resolve().is_relative_to(tmp_path.resolve())
    return home


@dataclass
class Installation:
    path: Path
    file: Path
    entry: dict
    run: Callable[[], str]
    asks_to_move_aside: bool = False  # only the rules file; Yoke backs up its own paths itself


@pytest.fixture(params=["agent", "skill", "rules"])
def install(request, home, monkeypatch):
    name = request.param
    if name == "rules":
        path = CLAUDE.home_path() / CLAUDE_PERSONAL_RULES_FILE
        return Installation(
            path, path, ledger.created_file_entry(path),
            lambda: "\n".join(personal.ensure_personal_files(CLAUDE)), asks_to_move_aside=True,
        )
    codex = HARNESS_MACHINE_HOOKS["codex"]
    codex.home_path().mkdir(parents=True)
    path = agents.skill_folder("codex")

    def run() -> str:
        return agents.ensure_skill_and_agents(harnesses=["codex"]).warning
    if name == "skill":
        monkeypatch.setattr(agents, "agent_files", lambda *_: {})
        return Installation(path, path / "SKILL.md", ledger.created_dir_entry(path), run)
    monkeypatch.setattr(agents, "_install_skill", lambda *_: None)
    path = agents.agents_dir("codex") / "yoke-engineer.toml"
    render = agents.agent_files
    monkeypatch.setattr(agents, "agent_files", lambda *args: {path.name: render(*args)[path.name]})
    return Installation(path, path, ledger.created_file_entry(path), run)


def test_busy_lock_leaves_missing_path_untouched_and_retry_records_it(install):
    with ledger.mutation():
        warning = install.run()
        assert not install.path.exists()
        assert not install.path.parent.exists()
        assert "retry" in warning.lower() or "run `yoke" in warning
    assert install.run() == ""
    assert install.file.is_file()
    assert is_recorded(install.entry)


def test_failed_save_keeps_and_names_unrecorded_path(install, monkeypatch):
    replace = ledger.os.replace

    def refuse_save(source, target):
        if Path(target) == ledger.ledger_path():
            raise OSError("simulated ledger save failure")
        return replace(source, target)

    monkeypatch.setattr(ledger.os, "replace", refuse_save)
    warning = install.run()

    assert install.file.is_file()
    assert not is_recorded(install.entry)
    assert str(install.path) in warning
    assert "simulated ledger save failure" in warning
    assert "left without a record" in warning
    assert f"move {install.path.parent} aside" not in warning
    assert (f"move {install.path} aside" in warning) == install.asks_to_move_aside


def test_persons_path_appearing_after_check_is_preserved(install, home, monkeypatch):
    mkdir = Path.mkdir
    armed = True

    def compete(path, *args, **kwargs):
        nonlocal armed
        result = mkdir(path, *args, **kwargs)
        if armed and path in (install.path, install.path.parent):
            armed = False
            install.file.parent.mkdir(parents=True, exist_ok=True)
            install.file.write_text("a person's file", encoding="utf-8")
        return result

    # At this point the installer has decided the destination was absent.
    monkeypatch.setattr(Path, "mkdir", compete)
    warning = install.run()
    assert f"{install.path} left without a record" not in warning

    assert install.file.read_text(encoding="utf-8") == "a person's file"
    assert not is_recorded(install.entry)
    _later_release(install, home, monkeypatch)
    install.run()
    revert_recorded()
    _assert_persons_file_kept(install)


def _assert_persons_file_kept(install):
    """Yoke-named paths keep the person's file as a backup; others keep it in place."""
    if install.path.name == "yoke" or install.path.name.startswith("yoke-"):
        [backup] = install.path.parent.parent.glob(f"yoke-backups/*/{install.path.name}")
        kept = backup / install.file.relative_to(install.path) if backup.is_dir() else backup
        assert kept.read_text(encoding="utf-8") == "a person's file"
        assert not install.path.exists()
    else:
        assert install.file.read_text(encoding="utf-8") == "a person's file"


@pytest.mark.parametrize("failure", ["busy", "create", "save"])
def test_rules_failure_is_visible_during_session_start(home, capsys, monkeypatch, failure):
    CLAUDE.home_path().mkdir(parents=True)
    assert not machine_hooks.ensure_harness(CLAUDE).failed
    target = CLAUDE.home_path() / CLAUDE_PERSONAL_RULES_FILE
    target.unlink()
    target.parent.rmdir()
    with ledger.mutation() as entries:
        entries.remove(recorded_entry(entries, ledger.created_file_entry(target)))
    monkeypatch.setattr(machine_hooks, "ensure_skill_and_agents", lambda **_: agents.SkillAgentsResult())
    if failure == "busy":
        with ledger.mutation():
            machine_hooks.ensure_machine_hooks_for_executor("claude-code", hook="SessionStart")
    else:
        mkdir, replace = Path.mkdir, ledger.os.replace

        def create(path, *args, **kwargs):
            if failure == "create" and path == target.parent:
                raise PermissionError("simulated create failure")
            return mkdir(path, *args, **kwargs)

        def save(source, path):
            if failure == "save" and path == ledger.ledger_path():
                raise OSError("simulated save failure")
            return replace(source, path)

        monkeypatch.setattr(Path, "mkdir", create)
        monkeypatch.setattr(ledger.os, "replace", save)
        machine_hooks.ensure_machine_hooks_for_executor("claude-code", hook="SessionStart")
    diagnostic = capsys.readouterr().err
    assert str(target) in diagnostic
    assert "retry" in diagnostic.lower() or "run `yoke" in diagnostic
    if failure == "busy":
        assert not target.exists()


def test_retired_agent_cleanup_lock_refusal_keeps_the_rest_of_the_install(home, monkeypatch):
    folder = agents.agents_dir("codex")
    folder.mkdir(parents=True)
    person = folder / "yoke-engineer.toml"
    person.write_text("mine", encoding="utf-8")
    retired = folder / "yoke-retired.toml"
    retired.write_bytes(agents.agent_files("codex", agents.shipped_tree_root())[person.name].encode())
    ledger.record(ledger.created_file_entry(retired))
    cleanup = agents._remove_retired

    def busy_cleanup(*args):
        with ledger.mutation():
            cleanup(*args)

    monkeypatch.setattr(agents, "_remove_retired", busy_cleanup)
    result = agents.ensure_skill_and_agents(harnesses=["codex"])
    assert any(str(person) in line for line in result.backups)
    assert "retired" in result.warning and "retry" in result.warning
    assert retired.is_file() and is_recorded(ledger.created_file_entry(retired))


def test_simulated_transient_windows_sharing_violation_is_retried(install, monkeypatch):
    replace = ledger.os.replace
    attempts = 0

    def sharing_violation(source, path):
        nonlocal attempts
        if path == ledger.ledger_path():
            attempts += 1
            if attempts == 1:
                raise PermissionError("simulated Windows sharing violation")
        return replace(source, path)

    monkeypatch.setattr(ledger.os, "replace", sharing_violation)
    monkeypatch.setattr(filesystem_safety, "_RETRY_SHARING_VIOLATIONS", True)
    assert install.run() == ""
    assert attempts >= 2
    assert is_recorded(install.entry)


def test_simulated_persistent_windows_save_failure_reports_agents_not_tried(home, monkeypatch):
    folder = agents.agents_dir("codex")
    folder.parent.mkdir(parents=True)
    monkeypatch.setattr(agents, "_install_skill", lambda *_: None)
    monkeypatch.setattr(filesystem_safety, "_RETRY_SHARING_VIOLATIONS", True)
    monkeypatch.setattr(filesystem_safety, "SHARING_RETRY_SECONDS", 0)
    replace = ledger.os.replace

    def sharing_violation(source, path):
        if path == ledger.ledger_path():
            raise PermissionError("simulated Windows sharing violation")
        return replace(source, path)

    monkeypatch.setattr(ledger.os, "replace", sharing_violation)
    result = agents.ensure_skill_and_agents(harnesses=["codex"])
    [written] = list(folder.iterdir())
    assert str(written) in result.warning
    assert "left without a record" in result.warning and "not tried" in result.warning
    assert ledger.read() == []


def _later_release(install, home, monkeypatch):
    if install.path.name == "yoke":
        render = agents.skill_files
        monkeypatch.setattr(agents, "skill_files", lambda tree: {
            name: data + b"\n<!-- Updated skill -->\n" for name, data in render(tree).items()
        })
    elif install.path.suffix == ".toml":
        render = agents.agent_files
        monkeypatch.setattr(agents, "agent_files", lambda *args: {
            name: text + "\n# Updated agent\n" for name, text in render(*args).items()
        })
    else:
        monkeypatch.setattr(personal, "shipped_rules_path", lambda: home / "updated/rules.md")


def test_busy_lock_defers_a_recorded_release_update(install, home, monkeypatch):
    assert install.run() == ""
    original = install.file.read_bytes()
    _later_release(install, home, monkeypatch)

    with ledger.mutation():
        warning = install.run()
        assert "record lock busy" in warning
        assert install.file.read_bytes() == original

    assert install.run() == ""
    assert install.file.read_bytes() != original
    assert is_recorded(install.entry)
    assert revert_recorded()[1] == []
    assert not install.path.exists()


def test_crash_before_ownership_save_keeps_a_persons_later_file(install, home, monkeypatch):
    class StoppedBeforeSave(BaseException):
        pass

    replace = ledger.os.replace

    def stop(source, target):
        if target == ledger.ledger_path():
            raise StoppedBeforeSave()
        return replace(source, target)

    with monkeypatch.context() as changes:
        changes.setattr(ledger.os, "replace", stop)
        with pytest.raises(StoppedBeforeSave):
            install.run()
    assert install.file.is_file() and not is_recorded(install.entry)

    install.file.write_text("a person's file", encoding="utf-8")
    _later_release(install, home, monkeypatch)
    warning = install.run()
    if install.path.name == "yoke" or install.path.name.startswith("yoke-"):
        assert warning == "" and is_recorded(install.entry)
    else:
        assert warning and not is_recorded(install.entry)
    assert revert_recorded()[1] == []
    _assert_persons_file_kept(install)


def test_write_failure_names_a_path_this_attempt_created(install, monkeypatch):
    def refuse_flush(_):
        raise OSError("simulated write failure")

    monkeypatch.setattr(ledger.os, "fsync", refuse_flush)
    warning = install.run()
    assert install.file.parent.exists() and not is_recorded(install.entry)
    assert f"{install.path} left without a record" in warning
    assert (f"move {install.path} aside" in warning) == install.asks_to_move_aside


def test_write_failure_does_not_call_a_recorded_path_unrecorded(home, monkeypatch):
    path = CLAUDE.home_path() / CLAUDE_PERSONAL_RULES_FILE
    assert not personal.ensure_personal_files(CLAUDE)
    monkeypatch.setattr(personal, "shipped_rules_path", lambda: home / "updated/rules.md")

    def refuse_flush(_):
        raise OSError("simulated write failure")

    monkeypatch.setattr(ledger.os, "fsync", refuse_flush)
    [warning] = personal.ensure_personal_files(CLAUDE)
    assert is_recorded(ledger.created_file_entry(path))
    assert str(path) in warning
    assert "left without a record" not in warning and "move" not in warning


def test_failed_skill_save_reports_later_skill_folders_not_tried(home, monkeypatch):
    for spec in (CLAUDE, HARNESS_MACHINE_HOOKS["codex"]):
        spec.home_path().mkdir(parents=True)
    which = [agents.skill_folder(name) for name in ("claude-code", "codex")]
    replace = ledger.os.replace

    def refuse_save(source, path):
        if path == ledger.ledger_path():
            raise PermissionError("simulated ledger save failure")
        return replace(source, path)

    monkeypatch.setattr(ledger.os, "replace", refuse_save)
    result = agents.ensure_skill_and_agents(harnesses=["claude-code", "codex"])
    written, = (folder for folder in which if folder.exists())
    skipped, = (folder for folder in which if not folder.exists())
    assert f"{written} left without a record" in result.warning
    assert f"{skipped}: not tried" in result.warning
    assert ledger.read() == []
