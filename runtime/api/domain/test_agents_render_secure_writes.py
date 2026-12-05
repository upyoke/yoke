"""Secure atomic-write regressions for harness config rendering."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from runtime.api.domain.agents_render_substrate_test_support import (
    _seed_minimal_canonical_tree,
)
from yoke_core.domain.agents_render import (
    CLAUDE_SETTINGS_PATH,
    CURSOR_HOOKS_PATH,
    write_all,
)


@pytest.fixture
def rendered_repo(tmp_path: Path):
    _seed_minimal_canonical_tree(tmp_path)
    with patch("yoke_core.domain.agents_render.AGENTS", ["architect"]):
        write_all(target_root=tmp_path)
        yield tmp_path


def test_render_does_not_follow_predictable_temp_symlink(
    rendered_repo: Path,
) -> None:
    victim = rendered_repo.parent / "outside-settings.json"
    victim.write_text("operator data\n", encoding="utf-8")
    target = rendered_repo / CLAUDE_SETTINGS_PATH
    expected = target.read_bytes()
    target.write_text("drift\n", encoding="utf-8")
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.symlink_to(victim)

    write_all(target_root=rendered_repo)

    assert victim.read_text(encoding="utf-8") == "operator data\n"
    assert temporary.is_symlink()
    assert target.read_bytes() == expected


@pytest.mark.parametrize("config_rel", [CLAUDE_SETTINGS_PATH, CURSOR_HOOKS_PATH])
def test_render_refuses_symlinked_config_parent(
    rendered_repo: Path,
    config_rel: Path,
) -> None:
    parent = rendered_repo / config_rel.parent
    real_parent = parent.with_name(f"{parent.name}-real")
    parent.rename(real_parent)
    parent.symlink_to(real_parent.name, target_is_directory=True)
    (real_parent / config_rel.name).write_text("drift\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="symlinked parent"):
        write_all(target_root=rendered_repo)
