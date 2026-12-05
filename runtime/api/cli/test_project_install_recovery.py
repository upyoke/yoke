"""Interrupted-apply recovery for project install."""

import json

import pytest

from runtime.api.cli.project_install_recovery_test_support import _commit, _file, _git
from yoke_cli.project_install import install_recovery as recovery
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_core.domain.project_install_test_helpers import make_bundle


@pytest.fixture(autouse=True)
def _checkout(tmp_path):
    """Install records live in the common Git directory: work in a checkout."""
    _git(tmp_path, "init", "-q", "-b", "main")


def test_an_interrupted_write_keeps_the_record_and_a_retry_converges(
    tmp_path, monkeypatch
):
    original = recovery.atomic_text

    def interrupted(path, text):
        if path.name != "install-pending.json":
            raise OSError("simulated power loss")
        original(path, text)

    monkeypatch.setattr(recovery, "atomic_text", interrupted)
    with pytest.raises(OSError, match="simulated power loss"):
        apply_bundle(tmp_path, make_bundle())
    assert recovery.pending_record(tmp_path)["checkout"]

    monkeypatch.setattr(recovery, "atomic_text", original)
    apply_bundle(tmp_path, make_bundle())
    assert not recovery.pending_record(tmp_path)
    assert apply_bundle(tmp_path, make_bundle())["contract_files_written"] == []


@pytest.mark.parametrize("failure", ["replace", "mkstemp"])
def test_failed_atomic_write_keeps_prior_manifest(tmp_path, monkeypatch, failure):
    path = _file(tmp_path, ".yoke/state.json", '{"old": true}\n')

    def refuse(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(
        recovery.os if failure == "replace" else recovery.tempfile, failure, refuse
    )
    with pytest.raises(ProjectInstallError, match="install_write_failed"):
        recovery.atomic_text(path, '{"new": true}\n')
    assert path.read_text() == '{"old": true}\n'
    assert list(path.parent.iterdir()) == [path]


def test_atomic_text_preserves_canonical_lf_bytes(tmp_path):
    path = tmp_path / "canonical.txt"

    recovery.atomic_text(path, "first\nsecond\n")

    assert path.read_bytes() == b"first\nsecond\n"


def test_apply_retains_recovery_until_finish_and_retry_converges(tmp_path):
    from yoke_cli.project_install import checkout_gate, recovery_checkout

    _file(tmp_path, "README.md", "project\n")
    _commit(tmp_path, "Create project")
    apply_bundle(tmp_path, make_bundle(), retain_pending=True)
    expected = recovery.pending_record(tmp_path)["checkout"]
    assert expected
    mismatched = {
        rel: recovery_checkout.state(tmp_path / rel)
        for rel, states in expected.items()
        if recovery_checkout.state(tmp_path / rel) not in states
    }
    assert not mismatched
    apply_bundle(tmp_path, make_bundle(), retain_pending=True)
    recovery.finish(tmp_path)
    assert not recovery.pending_record(tmp_path)
    assert not checkout_gate.porcelain(tmp_path)


@pytest.mark.parametrize("edited", [False, True])
def test_recovery_plans_only_the_status_line_that_install_owns(tmp_path, edited):
    from yoke_cli.project_install import recovery_checkout

    rel = ".claude/settings.local.json"
    key = "claude_settings_status_line"
    prior = {"type": "command", "command": "old-yoke-status-line"}
    wanted = {"type": "command", "command": "new-yoke-status-line"}
    apply_bundle(tmp_path, {**make_bundle(), key: prior})
    expected = wanted
    if edited:
        expected = {"type": "command", "command": "my-status-line"}
        _file(tmp_path, rel, json.dumps({"statusLine": expected}, indent=2) + "\n")

    bundle = {**make_bundle(), key: wanted}
    apply_bundle(tmp_path, bundle, retain_pending=True)

    target = tmp_path / rel
    assert json.loads(target.read_text())["statusLine"] == expected
    states = recovery.pending_record(tmp_path)["checkout"]
    if edited:
        assert rel not in states
    else:
        assert recovery_checkout.state(target) in states[rel]
    apply_bundle(tmp_path, bundle)
    assert json.loads(target.read_text())["statusLine"] == expected
