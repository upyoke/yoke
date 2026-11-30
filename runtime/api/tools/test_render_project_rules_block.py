"""The root AGENTS.md managed block is rendered from the shipped project rules."""

from __future__ import annotations

from pathlib import Path

from yoke_contracts.project_contract.managed_block import (
    MANAGED_BLOCK_BEGIN,
    MANAGED_BLOCK_END,
    render_block,
)
from yoke_core.tools import render_project_rules_block as family

REPO_ROOT = Path(__file__).resolve().parents[3]


def _seed(root: Path, source: str, agents: str) -> Path:
    (root / family.SOURCE).parent.mkdir(parents=True, exist_ok=True)
    (root / family.SOURCE).write_text(source, encoding="utf-8", newline="\n")
    (root / "AGENTS.md").write_text(agents, encoding="utf-8", newline="\n")
    return root / "AGENTS.md"


def test_render_rewrites_only_the_managed_block(tmp_path) -> None:
    stale = f"# Rules\n{render_block('old rule')}\n## Repo section\nkept\n"
    agents = _seed(tmp_path, "new rule\n", stale)

    checked = family.render(tmp_path, check=True)
    assert [o.path for o in checked.changed] == ["AGENTS.md"]
    assert agents.read_text(encoding="utf-8") == stale

    result = family.render(tmp_path)

    assert result.ok
    assert agents.read_text(encoding="utf-8") == (
        f"# Rules\n{render_block('new rule')}\n## Repo section\nkept\n"
    )
    assert not family.render(tmp_path, check=True).changed


def test_missing_block_fails_with_recovery(tmp_path) -> None:
    _seed(tmp_path, "rule\n", "# Rules without a block\n")

    result = family.render(tmp_path)

    assert not result.ok
    assert "restore the markers from git" in result.orphan_marker_errors[0]


def test_source_carrying_markers_or_absent_fails_closed(tmp_path) -> None:
    agents = _seed(
        tmp_path,
        f"{MANAGED_BLOCK_BEGIN}\nrule\n{MANAGED_BLOCK_END}\n",
        render_block("rule"),
    )
    before = agents.read_text(encoding="utf-8")

    marked = family.render(tmp_path)
    (tmp_path / family.SOURCE).unlink()
    absent = family.render(tmp_path)

    assert "without managed-block markers" in marked.orphan_marker_errors[0]
    assert "missing or non-text" in absent.orphan_marker_errors[0]
    assert agents.read_text(encoding="utf-8") == before


def test_checkout_root_rules_match_the_shipped_source() -> None:
    result = family.render(REPO_ROOT, check=True)

    assert result.ok and not result.changed, family.format_drift_summary_for_family(
        result, check=True
    )
