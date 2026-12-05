"""Installed-layout paths map to the Yoke source files they come from."""

from __future__ import annotations

from yoke_contracts.project_contract.source_installed_views import (
    HARNESS_MANIFEST_SOURCES,
    harness_manifest_view,
    view_or_source_present,
    view_source,
)


def test_view_source_names_the_committed_source() -> None:
    assert view_source(".yoke/docs/agents/rules.md") == "docs/public/agents/rules.md"
    for rel in HARNESS_MANIFEST_SOURCES:
        assert view_source(harness_manifest_view(rel)) == rel
    assert view_source(".yoke/BOARD.md") == ".yoke/BOARD.md"


def test_an_installed_path_is_present_through_its_source(tmp_path) -> None:
    source = tmp_path / "docs/public/agents/rules.md"
    source.parent.mkdir(parents=True)
    source.write_text("# Agent rules\n", encoding="utf-8")
    assert view_or_source_present(tmp_path, ".yoke/docs/agents/rules.md")
    assert not view_or_source_present(tmp_path, ".yoke/docs/agents/missing.md")
    assert not (tmp_path / ".yoke").exists()
