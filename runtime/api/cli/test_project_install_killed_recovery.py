"""A killed install resumes to a clean checkout."""

from __future__ import annotations

import pytest

from runtime.api.cli.project_install_recovery_test_support import _commit, _file, _git
from yoke_cli.project_install import checkout_gate, owned_cleanup
from yoke_cli.project_install import install_recovery as recovery
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_contracts.project_contract.file_line_policy import PROJECT_CONFIG_REL
from yoke_core.domain.project_contract import bundle_contract_files
from yoke_core.domain.project_install_test_helpers import make_bundle


def _bundle() -> dict:
    return make_bundle(contract=bundle_contract_files("Demo"))


@pytest.fixture
def killed(tmp_path):
    """A checkout whose install wrote everything and died before finishing."""
    _git(tmp_path, "init")
    _file(tmp_path, "README.md", "project\n")
    _commit(tmp_path, "Create project")
    apply_bundle(tmp_path, _bundle(), retain_pending=True)
    assert recovery.pending_record(tmp_path)
    return tmp_path


def test_retry_after_the_kill_finishes_with_a_clean_checkout(killed):
    recovery.clear_staging_leftovers(killed)
    apply_bundle(killed, _bundle(), retain_pending=True)
    recovery.finish(killed)

    assert not recovery.pending_record(killed)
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


def test_registration_intent_survives_a_kill_for_its_own_config_only(killed, tmp_path):
    config = killed / "machine.json"

    assert not owned_cleanup.registration_intended(killed, config)
    owned_cleanup.intend_registration(killed, config)
    assert owned_cleanup.registration_intended(killed, config)
    assert not owned_cleanup.registration_intended(killed, killed / "other.json")

