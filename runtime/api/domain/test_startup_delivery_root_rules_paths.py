"""The rules channel measures the files each harness reads before its first turn.

Sibling of ``test_startup_delivery_budget.py``, which holds the per-channel
budget coverage and is at the authored-file line cap.
"""

from __future__ import annotations

from pathlib import Path

from yoke_core.domain import startup_delivery_budget as delivery


def _claude_root_rules(root: Path) -> dict:
    report = delivery.startup_delivery_report(root)
    return next(
        row
        for row in report["channels"]
        if row["harness_id"] == "claude" and row["channel"] == "root_rules"
    )


def test_root_rules_measure_the_checkout_agents_file(tmp_path) -> None:
    (tmp_path / "AGENTS.md").write_text("x" * 100, encoding="utf-8")

    claude = _claude_root_rules(tmp_path)
    assert claude["bytes"] == 100, claude["contributors"]
    paths = [c["path"] for c in claude["contributors"] if c.get("resolved")]
    assert paths == ["AGENTS.md"]


def test_an_unresolvable_contributor_is_named_not_counted_as_zero(tmp_path) -> None:
    """A contributor nobody can find is a measurement gap, not headroom."""
    claude = _claude_root_rules(tmp_path)
    unresolved = [c for c in claude["contributors"] if not c.get("resolved")]
    assert len(unresolved) == 1
    assert "AGENTS.md" in unresolved[0]["path"]
