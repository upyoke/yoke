"""The source checkout shares one native project instruction contract."""

import json
from pathlib import Path

from yoke_contracts.project_contract.managed_block import MANAGED_BLOCK_BEGIN

REPO = Path(__file__).resolve().parents[2]


def test_repository_rules_carry_no_managed_block():
    """Shared rules live in the agent rules doc; AGENTS.md is team-owned."""
    assert MANAGED_BLOCK_BEGIN not in (REPO / "AGENTS.md").read_text()


def test_all_harnesses_declare_the_same_canonical_instruction_source():
    for harness in ("claude", "codex", "cursor"):
        manifest = json.loads(
            (REPO / "runtime/harness" / harness / "manifest.json").read_text()
        )
        assert manifest["cli"]["project_discovery"]["instruction_file"] == "AGENTS.md"
    for name in ("CLAUDE.md", "CODEX.md", "CURSOR.md"):
        assert not (REPO / name).exists()
