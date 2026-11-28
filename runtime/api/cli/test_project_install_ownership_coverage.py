"""Every digest-tracked install destination has released-content evidence."""

import pytest

from runtime.api.cli.project_install_recovery_test_support import _file
from yoke_cli.project_install import (
    released_bundle_files as released,
)
from yoke_cli.project_install.files import sha256_text
from yoke_contracts.project_contract.installed_layer import INSTALLED_LAYER_RECEIPT_REL


PATHS = (
    INSTALLED_LAYER_RECEIPT_REL,
    ".claude/rules/yoke.md",
    ".yoke/harness/claude/manifest.json",
    ".yoke/harness/codex/manifest.json",
    ".yoke/harness/cursor/manifest.json",
)


def test_built_bundle_has_source_proof_for_every_file(
    tmp_path, monkeypatch
):
    from yoke_core.domain import install_bundle, install_bundle_project as project
    from yoke_core.domain import project_policy_capabilities

    # Only project/database metadata is stubbed: all bundle files are real sources.
    monkeypatch.setattr(
        project, "_project_row", lambda *a: ("example", "Example", "main")
    )
    monkeypatch.setattr(project, "_contract_files", lambda *a: [])
    monkeypatch.setattr(project, "_strategy_files", lambda *a: [])
    monkeypatch.setattr(
        project_policy_capabilities, "ensure_default_policy_capabilities", lambda *a: {}
    )

    class Connection:
        def commit(self):
            pass

    bundle = project.build_project_bundle(1, Connection())
    root = install_bundle.server_tree_root()
    expected = set()
    for entry in bundle["files"]:
        rel = entry["path"]
        expected.add(rel)
        _file(tmp_path, rel, entry["content"])
        source = released._source_path(rel)
        if rel == INSTALLED_LAYER_RECEIPT_REL:
            assert source is None
        else:
            assert source is not None, rel
            assert (root / source).read_bytes() == entry["content"].encode(), rel
    assert expected


@pytest.mark.parametrize("rel", PATHS[1:])
def test_release_catalogue_proves_rules_and_harness_views(monkeypatch, rel):
    content = "released content\n"
    source = (
        "runtime/harness/claude/rules/yoke.md"
        if rel.startswith(".claude/")
        else rel.replace(".yoke/", "runtime/", 1)
    )
    monkeypatch.setattr(released, "source_checkout_root", lambda _: None)
    monkeypatch.setattr(
        released, "_catalogue", lambda: {source: [sha256_text(content)]}
    )
    proof = released.ReleasedBundleFiles()
    assert proof.proves(rel, content)
    assert not proof.proves(rel, "local edit\n")
