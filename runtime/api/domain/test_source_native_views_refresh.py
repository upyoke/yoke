"""A Yoke source checkout recreates its native harness views from sources."""

from __future__ import annotations

from pathlib import Path

import pytest

from runtime.api.domain.native_view_test_support import seed_native_view_sources
from yoke_contracts.project_contract.source_native_views import (
    NATIVE_AGENT_LINKS,
    SourceViewError,
    refresh_source_native_views,
)


def _checkout(root: Path) -> Path:
    (root / "runtime/harness").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "yoke"\n')
    seed_native_view_sources(root)
    return root


def _assert_native_views_point_at_sources(root: Path) -> None:
    for native, source in NATIVE_AGENT_LINKS:
        view = root / native
        assert view.exists(), f"{native} was not recreated"
        assert view.resolve() == (root / source).resolve(), f"{native} -> {view.resolve()}"


def test_refresh_creates_every_native_view_once(tmp_path) -> None:
    root = _checkout(tmp_path)

    changed = refresh_source_native_views(root)

    assert set(changed) == {native.as_posix() for native, _ in NATIVE_AGENT_LINKS}
    _assert_native_views_point_at_sources(root)
    assert refresh_source_native_views(root) == []
    assert not (root / ".yoke").exists()


def test_deleted_native_views_come_back_on_refresh(tmp_path) -> None:
    root = _checkout(tmp_path)
    refresh_source_native_views(root)
    for native, _source in NATIVE_AGENT_LINKS:
        (root / native).unlink()

    changed = refresh_source_native_views(root)

    assert set(changed) == {native.as_posix() for native, _ in NATIVE_AGENT_LINKS}
    _assert_native_views_point_at_sources(root)


def test_outside_a_source_checkout_refresh_does_nothing(tmp_path) -> None:
    assert refresh_source_native_views(tmp_path) == []


def test_missing_native_view_source_refuses_with_recovery(tmp_path) -> None:
    root = _checkout(tmp_path)
    (root / "runtime/harness/codex/hooks.json").unlink()

    with pytest.raises(SourceViewError, match="runtime/harness/codex/hooks.json.*yoke agents render"):
        refresh_source_native_views(root)
