"""Yoke always owns its yoke-* agent paths and its yoke skill folder.

Anything else at those paths is moved aside to a named backup before Yoke's
copy is written and recorded; an identical copy is only recorded. Paths that
are not Yoke-named keep their own rules.
"""

from pathlib import Path

import pytest

from runtime.api.tools.test_harness_install_lock import home as home, install as install
from yoke_contracts import filesystem_safety, harness_settings_ledger as ledger
from yoke_contracts import machine_skill_agents_install as agents
from yoke_contracts.harness_settings_revert import revert_recorded

OWNED = pytest.mark.parametrize("install", ["agent", "skill"], indirect=True)


def _backups(install) -> list[Path]:
    return sorted(install.path.parent.parent.glob(f"yoke-backups/*/{install.path.name}"))


def _kept(install, backup: Path) -> Path:
    return backup / install.file.relative_to(install.path) if backup.is_dir() else backup


def _yokes_copy(install) -> dict[Path, bytes]:
    """Every file of Yoke's installed copy, by path, then uninstalled again."""
    install.run()
    files = [install.path] if install.path.is_file() else [p for p in install.path.rglob("*") if p.is_file()]
    data = {path: path.read_bytes() for path in files}
    revert_recorded()
    ledger.ledger_path().unlink()  # uninstall deletes the machine home, record included
    assert not install.path.exists()
    return data


@OWNED
def test_a_foreign_file_is_backed_up_and_replaced(install):
    install.file.parent.mkdir(parents=True, exist_ok=True)
    install.file.write_text("someone else's file", encoding="utf-8")

    assert install.run() == ""
    [backup] = _backups(install)
    assert _kept(install, backup).read_text(encoding="utf-8") == "someone else's file"
    assert install.file.read_text(encoding="utf-8") != "someone else's file"
    assert install.entry in ledger.read()


@OWNED
def test_an_edited_copy_is_backed_up_and_replaced(install):
    shipped = _yokes_copy(install)[install.file]
    install.file.parent.mkdir(parents=True, exist_ok=True)
    install.file.write_bytes(shipped + b"\nmy own line\n")

    assert install.run() == ""
    [backup] = _backups(install)
    assert _kept(install, backup).read_bytes() == shipped + b"\nmy own line\n"
    assert install.file.read_bytes() == shipped
    assert install.entry in ledger.read()


@OWNED
def test_an_identical_copy_is_recorded_without_a_backup(install):
    for path, data in _yokes_copy(install).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    assert install.run() == ""
    assert _backups(install) == []
    assert install.entry in ledger.read()
    revert_recorded()
    assert not install.path.exists()


@OWNED
def test_a_failed_save_converges_on_the_next_run(install, monkeypatch):
    replace = ledger.os.replace

    def refuse_ledger(source, target):
        if Path(target) == ledger.ledger_path():
            raise PermissionError("simulated save failure")
        return replace(source, target)

    with monkeypatch.context() as changes:
        changes.setattr(ledger.os, "replace", refuse_ledger)
        changes.setattr(filesystem_safety, "_RETRY_SHARING_VIOLATIONS", False)
        assert ledger.SAVE_FAILED in install.run()
    assert install.file.exists() and install.entry not in ledger.read()

    assert install.run() == ""
    assert install.entry in ledger.read() and _backups(install) == []
    revert_recorded()
    assert not install.path.exists()


def test_a_file_that_is_not_yoke_named_is_untouched(home):
    folder = agents.agents_dir("codex")
    folder.mkdir(parents=True)
    mine = folder / "my-agent.toml"
    mine.write_text("mine", encoding="utf-8")

    assert not agents.ensure_skill_and_agents(harnesses=["codex"]).reason
    assert mine.read_text(encoding="utf-8") == "mine"
    assert not (folder.parent / "yoke-backups").exists()
    assert ledger.created_file_entry(mine) not in ledger.read()
    revert_recorded()
    assert mine.read_text(encoding="utf-8") == "mine"


@OWNED
def test_no_backup_lands_where_a_harness_loads_agents_or_skills(install):
    install.file.parent.mkdir(parents=True, exist_ok=True)
    install.file.write_text("someone else's file", encoding="utf-8")

    assert install.run() == ""
    [backup] = _backups(install)
    assert backup.parent.parent.name == agents.BACKUP_FOLDER
    assert backup.parent.parent.parent == install.path.parent.parent
    loaded = install.path.parent
    assert sorted(p.name for p in loaded.iterdir()) == [install.path.name]


def test_a_current_install_passes_while_another_process_holds_the_record_lock(home):
    """Nothing to write and nothing retired: no lock, so a concurrent install can't fail it."""
    agents.agents_dir("codex").parent.mkdir(parents=True, exist_ok=True)
    assert not agents.ensure_skill_and_agents(harnesses=["codex"]).reason
    with ledger.mutation():
        result = agents.ensure_skill_and_agents(harnesses=["codex"])
    assert result.reason == "" and result.warning == ""
