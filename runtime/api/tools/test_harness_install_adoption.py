"""Yoke's own copy left unrecorded by a failed save is adopted; an edited one never is."""

from pathlib import Path

import pytest

from runtime.api.tools.test_harness_install_lock import home as home, install as install
from yoke_contracts import filesystem_safety, harness_settings_ledger as ledger
from yoke_contracts.harness_settings_revert import revert_recorded


def _install_with_failed_save(install, monkeypatch) -> str:
    replace = ledger.os.replace

    def refuse_ledger(source, target):
        if Path(target) == ledger.ledger_path():
            raise PermissionError("simulated save failure")
        return replace(source, target)

    with monkeypatch.context() as changes:
        changes.setattr(ledger.os, "replace", refuse_ledger)
        changes.setattr(filesystem_safety, "_RETRY_SHARING_VIOLATIONS", False)
        return install.run()


@pytest.mark.parametrize("install", ["agent", "skill"], indirect=True)
def test_retry_after_a_failed_save_records_yokes_copy_silently(install, monkeypatch):
    warning = _install_with_failed_save(install, monkeypatch)
    assert ledger.SAVE_FAILED in warning
    assert install.file.exists() and install.entry not in ledger.read()

    assert install.run() == ""
    assert install.entry in ledger.read()
    assert install.run() == ""
    revert_recorded()
    assert not install.path.exists()


@pytest.mark.parametrize("install", ["agent", "skill"], indirect=True)
def test_an_edited_copy_is_never_adopted(install, monkeypatch):
    _install_with_failed_save(install, monkeypatch)
    edited = install.file.read_bytes() + b"\nmy own line\n"
    install.file.write_bytes(edited)

    warning = install.run()
    assert warning and install.entry not in ledger.read()
    assert install.file.read_bytes() == edited
    revert_recorded()
    assert install.file.read_bytes() == edited
