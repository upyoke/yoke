"""A killed install resumes to a clean checkout."""

from __future__ import annotations

import shutil

import pytest

from runtime.api.cli.project_install_recovery_test_support import _commit, _file, _git
from yoke_cli.project_install import checkout_gate, instruction_discovery
from yoke_cli.project_install import owned_cleanup, skill_discovery
from yoke_cli.project_install import install_recovery as recovery
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_cli.project_install.file_line_managed_exceptions import (
    ensure_managed_file_line_exceptions,
    planned_config_text,
)
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_core.domain.project_contract import bundle_contract_files
from yoke_core.domain.project_install_test_helpers import make_bundle


def _bundle() -> dict:
    bundle = make_bundle(contract=bundle_contract_files("Demo"))
    bundle["managed_markdown"] = {
        "blocks": {"main": "# Yoke rules\n"},
        "targets": [{"path": "AGENTS.md", "block": "main"}],
    }
    return bundle


@pytest.fixture
def killed(tmp_path, monkeypatch):
    """A checkout whose install wrote everything and died before finishing."""
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    _git(tmp_path, "init")
    _file(tmp_path, "README.md", "project\n")
    _commit(tmp_path, "Create project")
    apply_bundle(tmp_path, _bundle(), retain_pending=True)
    assert recovery.pending(tmp_path)
    return tmp_path


def test_retry_after_the_kill_finishes_with_a_clean_checkout(killed):
    assert "AGENTS.md" in (killed / PROJECT_CONFIG_REL).read_text("utf-8")
    recovery.clear_staging_leftovers(killed)
    apply_bundle(killed, _bundle(), retain_pending=True)
    recovery.finish(killed, recovery.pending(killed))

    assert not recovery.pending(killed)
    assert not checkout_gate.porcelain(killed)


def test_recovery_removes_a_killed_writes_staging_file(killed):
    planned = killed / PROJECT_CONFIG_REL
    leftover = planned.with_name(f".{planned.name}i2iaao56")
    leftover.write_text("partial", encoding="utf-8")
    lookalike = planned.with_name(f".{planned.name}.mine")
    lookalike.write_text("mine", encoding="utf-8")

    recovery.clear_staging_leftovers(killed)

    assert not leftover.exists() and lookalike.read_text("utf-8") == "mine"


def test_a_tracked_file_named_like_a_staging_file_is_kept(killed):
    planned = killed / PROJECT_CONFIG_REL
    kept = planned.with_name(f".{planned.name}abcd1234")
    kept.write_text("tracked", encoding="utf-8")
    _git(killed, "add", "-f", str(kept.relative_to(killed)))

    recovery.clear_staging_leftovers(killed)

    assert kept.read_text("utf-8") == "tracked"


def _skill_copy(root):
    rel = next(iter(skill_discovery.SKILL_DISCOVERY_LINKS))
    entry = root / rel
    source = (entry.parent / skill_discovery.SKILL_DISCOVERY_LINKS[rel]).resolve()
    if entry.is_symlink():
        entry.unlink()
    else:
        shutil.rmtree(entry)
    shutil.copytree(source, entry)
    return rel, entry


def test_a_killed_installs_own_skill_copy_is_still_its_own(killed):
    rel, entry = _skill_copy(killed)

    assert skill_discovery.entry_state(killed, rel) == skill_discovery.COPIED
    next(path for path in entry.rglob("*") if path.is_file()).unlink()  # killed mid-copy
    assert skill_discovery.entry_state(killed, rel) == skill_discovery.COPIED


@pytest.mark.parametrize("change", ["edited", "added"])
def test_an_operators_change_to_the_copy_stays_foreign(killed, change):
    rel, entry = _skill_copy(killed)
    if change == "edited":
        next(p for p in entry.rglob("*") if p.is_file()).write_text("mine", "utf-8")
    else:
        (entry / "my-notes.md").write_text("mine", encoding="utf-8")

    assert skill_discovery.entry_state(killed, rel) == skill_discovery.FOREIGN


def test_a_copy_without_an_interrupted_install_stays_foreign(killed):
    rel, _entry = _skill_copy(killed)
    (killed / recovery.PENDING_REL).unlink()

    assert skill_discovery.entry_state(killed, rel) == skill_discovery.FOREIGN


def test_registration_intent_survives_a_kill_for_its_own_config_only(killed, tmp_path):
    config = killed / "machine.json"

    assert not owned_cleanup.registration_intended(killed, config)
    owned_cleanup.intend_registration(killed, config)
    assert owned_cleanup.registration_intended(killed, config)
    assert not owned_cleanup.registration_intended(killed, killed / "other.json")


@pytest.mark.parametrize(
    "original", ["", "a=1", "a=1\n", "file_line_exception=AGENTS.md # why\n", "a=1\r\n"]
)
def test_planned_config_is_what_the_install_writes(tmp_path, original):
    config = tmp_path / PROJECT_CONFIG_REL
    config.parent.mkdir(parents=True)
    config.write_bytes(original.encode("utf-8"))
    read = config.read_text(encoding="utf-8")

    ensure_managed_file_line_exceptions(tmp_path, ["AGENTS.md"])

    assert config.read_bytes().decode("utf-8") == planned_config_text(read, ["AGENTS.md"])
