"""Yoke always owns its yoke-* agent paths and its yoke skill folder.

Anything that differs from what Yoke wrote there, including a recorded copy a
person edited, is moved aside to a named backup before Yoke's copy is written
and recorded. Yoke's own unchanged earlier copy is updated in place, and an
identical copy is only recorded. Paths that are not Yoke-named keep their own
rules.
"""

from pathlib import Path

import pytest

from runtime.api.tools.test_harness_install_lock import home as home, install as install
from yoke_contracts import filesystem_safety, harness_settings_ledger as ledger
from yoke_contracts import machine_skill_agents_install as agents
from yoke_contracts.harness_install_backups import BACKUP_FOLDER, backup_notes, move_aside
from yoke_contracts.harness_install_path import disk_digest, is_recorded, recorded_entry
from yoke_contracts.harness_settings_revert import revert_recorded

OWNED = pytest.mark.parametrize("install", ["agent", "skill"], indirect=True)
MY_LINE = b"\nmy own line\n"


def _backups(install) -> list[Path]:
    return sorted(install.path.parent.parent.glob(f"{BACKUP_FOLDER}/*/{install.path.name}"))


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


def _set_recorded_hash(install, digest) -> None:
    """Make the record say Yoke wrote *digest* (``None``: a record from before hashes)."""
    with ledger.mutation() as entries:
        entry = recorded_entry(entries, install.entry)
        entry.pop("sha256", None)
        if digest is not None:
            entry["sha256"] = digest


@OWNED
def test_a_foreign_file_is_backed_up_and_replaced(install):
    install.file.parent.mkdir(parents=True, exist_ok=True)
    install.file.write_text("someone else's file", encoding="utf-8")

    assert install.run() == ""
    [backup] = _backups(install)
    assert _kept(install, backup).read_text(encoding="utf-8") == "someone else's file"
    assert install.file.read_text(encoding="utf-8") != "someone else's file"
    assert is_recorded(install.entry)


@OWNED
def test_a_recorded_copy_a_person_edited_is_backed_up_and_replaced(install):
    assert install.run() == ""
    shipped = install.file.read_bytes()
    install.file.write_bytes(shipped + MY_LINE)
    if install.path.is_dir():
        (install.path / "my-notes.md").write_text("mine", encoding="utf-8")

    assert install.run() == ""
    [backup] = _backups(install)
    assert _kept(install, backup).read_bytes() == shipped + MY_LINE
    if backup.is_dir():
        assert (backup / "my-notes.md").read_text(encoding="utf-8") == "mine"
        assert not (install.path / "my-notes.md").exists()
    assert install.file.read_bytes() == shipped
    assert recorded_entry(ledger.read(), install.entry)["sha256"] == disk_digest(install.path, backup.is_dir())


@OWNED
def test_uninstall_keeps_a_copy_a_person_edited(install):
    assert install.run() == ""
    shipped = install.file.read_bytes()
    install.file.write_bytes(shipped + MY_LINE)

    lines, failures = revert_recorded()

    assert failures == []
    assert f"kept {install.path}: it was changed after Yoke wrote it" in lines
    assert install.file.read_bytes() == shipped + MY_LINE


@pytest.mark.parametrize("install", ["skill"], indirect=True)
def test_uninstall_keeps_a_skill_folder_with_an_added_file(install):
    assert install.run() == ""
    added = install.path / "my-notes.md"
    added.write_text("mine", encoding="utf-8")

    lines, _ = revert_recorded()

    assert f"kept {install.path}: it was changed after Yoke wrote it" in lines
    assert added.read_text(encoding="utf-8") == "mine"


@OWNED
def test_yokes_unchanged_earlier_copy_is_updated_without_a_backup(install):
    assert install.run() == ""
    shipped = install.file.read_bytes()
    install.file.write_bytes(shipped + MY_LINE)  # what an earlier release wrote
    _set_recorded_hash(install, disk_digest(install.path, install.path.is_dir()))

    assert install.run() == ""
    assert _backups(install) == []
    assert install.file.read_bytes() == shipped


@OWNED
def test_a_record_without_a_hash_backs_up_a_copy_that_differs(install):
    assert install.run() == ""
    shipped = install.file.read_bytes()
    install.file.write_bytes(shipped + MY_LINE)
    _set_recorded_hash(install, None)

    assert install.run() == ""
    [backup] = _backups(install)
    assert _kept(install, backup).read_bytes() == shipped + MY_LINE
    assert install.file.read_bytes() == shipped
    assert "sha256" in recorded_entry(ledger.read(), install.entry)


@OWNED
def test_a_record_without_a_hash_keeps_a_shipped_copy_without_a_backup(install):
    assert install.run() == ""
    _set_recorded_hash(install, None)

    assert install.run() == ""
    assert _backups(install) == []
    assert "sha256" in recorded_entry(ledger.read(), install.entry)


@OWNED
def test_an_identical_copy_is_recorded_without_a_backup(install):
    for path, data in _yokes_copy(install).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    assert install.run() == ""
    assert _backups(install) == []
    assert is_recorded(install.entry)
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
        warning = install.run()
    assert ledger.SAVE_FAILED in warning and "aside" not in warning
    assert install.file.exists() and not is_recorded(install.entry)

    assert install.run() == ""
    assert is_recorded(install.entry) and _backups(install) == []
    revert_recorded()
    assert not install.path.exists()


def test_a_file_that_is_not_yoke_named_is_untouched(home):
    folder = agents.agents_dir("codex")
    folder.mkdir(parents=True)
    mine = folder / "my-agent.toml"
    mine.write_text("mine", encoding="utf-8")

    assert not agents.ensure_skill_and_agents(harnesses=["codex"]).reason
    assert mine.read_text(encoding="utf-8") == "mine"
    assert not (folder.parent / BACKUP_FOLDER).exists()
    assert not is_recorded(ledger.created_file_entry(mine))
    revert_recorded()
    assert mine.read_text(encoding="utf-8") == "mine"


@OWNED
def test_no_backup_lands_where_a_harness_loads_agents_or_skills(install):
    install.file.parent.mkdir(parents=True, exist_ok=True)
    install.file.write_text("someone else's file", encoding="utf-8")

    assert install.run() == ""
    [backup] = _backups(install)
    assert backup.parent.parent.name == BACKUP_FOLDER
    assert backup.parent.parent.parent == install.path.parent.parent
    loaded = install.path.parent
    assert sorted(p.name for p in loaded.iterdir()) == [install.path.name]


def test_a_backup_name_already_taken_gets_a_new_name(tmp_path):
    path = tmp_path / "agents" / "yoke-x.md"
    path.parent.mkdir()
    path.write_text("first", encoding="utf-8")
    kept = move_aside(path, "20261207T000000000000Z")
    path.write_text("second", encoding="utf-8")
    again = move_aside(path, "20261207T000000000000Z")
    assert kept.read_text(encoding="utf-8") == "first"
    assert again.name == "yoke-x.md.2" and again.read_text(encoding="utf-8") == "second"


def test_backup_notes_name_the_latest_pass_and_count_older_ones(tmp_path):
    root = tmp_path / BACKUP_FOLDER
    for stamp, names in (("20261201T000000000000Z", ["yoke-a.md", "yoke"]), ("20261207T000000000000Z", ["yoke-b.md"])):
        for name in names:
            (root / stamp).mkdir(parents=True, exist_ok=True)
            (root / stamp / name).write_text("x", encoding="utf-8")
    assert backup_notes([root]) == [
        f"your earlier yoke-b.md is kept at {root / '20261207T000000000000Z' / 'yoke-b.md'}",
        f"2 older backups kept in {root}",
    ]


def test_a_current_install_passes_while_another_process_holds_the_record_lock(home):
    """Nothing to write and nothing retired: no lock, so a concurrent install can't fail it."""
    agents.agents_dir("codex").parent.mkdir(parents=True, exist_ok=True)
    assert not agents.ensure_skill_and_agents(harnesses=["codex"]).reason
    with ledger.mutation():
        result = agents.ensure_skill_and_agents(harnesses=["codex"])
    assert result.reason == "" and result.warning == ""
