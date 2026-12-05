"""Positive install ownership and interrupted-apply recovery."""

from yoke_contracts.project_contract.install_manifest import install_manifest_path
from runtime.api.cli.project_install_recovery_test_support import (
    _commit as _commit,
    _file as _file,
    _git as _git,
)


import json
import pytest
from yoke_cli.project_install import install_recovery as recovery
from yoke_cli.project_install import instruction_discovery
from yoke_cli.project_install.bundle_apply import apply_bundle
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_cli.project_install.files import sha256_text
from yoke_core.domain.project_install_test_helpers import make_bundle


@pytest.fixture(autouse=True)
def _checkout(tmp_path):
    """Install records live in the common Git directory: work in a checkout."""
    _git(tmp_path, "init", "-q", "-b", "main")


def test_a_committed_install_file_is_left_as_the_project_tracks_it(tmp_path, monkeypatch):
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    bundle = make_bundle()
    rel = bundle["files"][0]["path"]
    _file(tmp_path, rel, "older installer content\n")
    _commit(tmp_path, "Install Yoke operating layer 1.0.0")
    prior = {
        "manifest_schema": 1,
        "files": {rel: sha256_text("newer release content\n")},
    }
    report = apply_bundle(tmp_path, bundle, prior_manifest=prior)
    assert rel in report["tracked_paths_preserved"]
    assert report["install_drift"]["changed"] == []
    assert (tmp_path / rel).read_text() == "older installer content\n"


def test_missing_and_half_applied_files_converge_then_refresh_is_clean(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    bundle = make_bundle()
    apply_bundle(tmp_path, bundle)
    rel = bundle["files"][0]["path"]
    (tmp_path / rel).unlink()
    assert apply_bundle(tmp_path, bundle)["install_drift"]["missing"] == [rel]
    newer = dict(
        bundle,
        files=[
            dict(e, content=e["content"] + "\nnew release\n") for e in bundle["files"]
        ],
    )
    original = recovery.atomic_text
    calls = 0

    def interrupted(path, text):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise OSError("simulated power loss")
        original(path, text)

    monkeypatch.setattr(recovery, "atomic_text", interrupted)
    with pytest.raises(OSError, match="simulated power loss"):
        apply_bundle(tmp_path, newer)
    assert recovery.pending(tmp_path)
    newest = dict(
        newer,
        files=[
            dict(e, content=e["content"] + "another release\n") for e in newer["files"]
        ],
    )
    monkeypatch.setattr(recovery, "atomic_text", original)
    assert apply_bundle(tmp_path, newest)["install_drift"]["interrupted"]
    assert not recovery.pending(tmp_path)
    assert apply_bundle(tmp_path, newest)["files_written"] == []
    manifest = json.loads(install_manifest_path(tmp_path).read_text())
    assert all(
        sha256_text((tmp_path / p).read_text()) == sha
        for p, sha in manifest["files"].items()
    )


def test_local_canonical_edits_refuse_before_mutation(tmp_path, monkeypatch):
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    bundle = make_bundle()
    apply_bundle(tmp_path, bundle)
    path = _file(tmp_path, bundle["files"][0]["path"], "my local edit\n")
    with pytest.raises(ProjectInstallError, match="install_drift_local_edits"):
        apply_bundle(tmp_path, bundle)
    assert path.read_text() == "my local edit\n"
    assert not recovery.pending(tmp_path)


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


def test_crlf_only_interrupted_output_is_accepted_as_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    _file(tmp_path, "README.md", "project\n")
    _commit(tmp_path, "Create project")
    bundle = make_bundle()
    apply_bundle(tmp_path, bundle, retain_pending=True)
    skill = tmp_path / bundle["files"][0]["path"]
    skill.write_bytes(skill.read_bytes().replace(b"\n", b"\r\n"))

    apply_bundle(tmp_path, bundle, retain_pending=True)

    # Git converts line endings on Windows checkouts; that is not an edit.
    assert skill.read_bytes() == b"# yoke\r\n"


def test_packaged_release_hashes_prove_old_bytes_without_source(tmp_path, monkeypatch):
    from yoke_cli.project_install import released_bundle_files as released

    content = "immutable released skill\n"
    monkeypatch.setattr(released, "source_checkout_root", lambda _: None)
    monkeypatch.setattr(
        released, "_catalogue", lambda: {"skills/old/SKILL.md": [sha256_text(content)]}
    )
    proof = released.ReleasedBundleFiles()
    assert proof.proves(".agents/skills/yoke/old/SKILL.md", content)
    assert not proof.proves(".agents/skills/yoke/old/SKILL.md", "user edit\n")


def test_apply_retains_recovery_until_finish_and_retry_converges(tmp_path, monkeypatch):
    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    from yoke_cli.project_install import checkout_gate, recovery_checkout

    _file(tmp_path, "README.md", "project\n")
    _commit(tmp_path, "Create project")
    apply_bundle(tmp_path, make_bundle(), retain_pending=True)
    assert recovery.pending(tmp_path)
    expected = recovery.pending_record(tmp_path)["checkout"]
    mismatched = {
        rel: recovery_checkout.state(tmp_path / rel)
        for rel, states in expected.items()
        if recovery_checkout.state(tmp_path / rel) not in states
    }
    assert not mismatched
    retried = apply_bundle(tmp_path, make_bundle(), retain_pending=True)
    assert retried["install_drift"]["interrupted"]
    recovery.finish(tmp_path, recovery.pending(tmp_path))
    assert not recovery.pending(tmp_path)
    assert not checkout_gate.porcelain(tmp_path)


@pytest.mark.parametrize("modified", [False, True])
def test_upgrade_removes_released_doc_and_preserves_local_edit(
    tmp_path, monkeypatch, modified
):
    from yoke_cli.project_install import released_bundle_files as released

    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
    old = make_bundle()
    rel, content = ".yoke/docs/retired-example.md", "immutable released documentation\n"
    old["files"] = [*old["files"], dict(path=rel, content=content)]
    apply_bundle(tmp_path, old)
    monkeypatch.setattr(released, "source_checkout_root", lambda _: None)
    monkeypatch.setattr(
        released,
        "_catalogue",
        lambda: {"docs/retired-example.md": [sha256_text(content)]},
    )
    assert released.ReleasedBundleFiles().proves(rel, content)
    path = tmp_path / rel
    if modified:
        path.write_text("local documentation changes\n")
        with pytest.raises(ProjectInstallError, match="install_drift_local_edits"):
            apply_bundle(tmp_path, make_bundle())
        assert path.read_text() == "local documentation changes\n"
        assert not recovery.pending(tmp_path)
    else:
        report = apply_bundle(tmp_path, make_bundle())
        assert rel in report["files_pruned"]
        assert not path.exists()


@pytest.mark.parametrize("edited", [False, True])
def test_recovery_plans_only_the_status_line_that_install_owns(
    tmp_path, monkeypatch, edited
):
    from yoke_cli.project_install import recovery_checkout

    monkeypatch.setattr(instruction_discovery.shutil, "which", lambda _: None)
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
    apply_bundle(tmp_path, bundle, operation="refresh", retain_pending=True)

    target = tmp_path / rel
    assert json.loads(target.read_text())["statusLine"] == expected
    states = recovery.pending_record(tmp_path)["checkout"]
    if edited:
        assert rel not in states
    else:
        assert recovery_checkout.state(target) in states[rel]
    apply_bundle(tmp_path, bundle, operation="refresh")
    assert json.loads(target.read_text())["statusLine"] == expected
