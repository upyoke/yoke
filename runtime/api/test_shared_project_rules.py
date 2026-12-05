"""The source checkout shares one native project instruction contract."""

import json
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]


def test_all_harnesses_declare_the_same_canonical_instruction_source():
    for harness in ("claude", "codex", "cursor"):
        manifest = json.loads(
            (REPO / "runtime/harness" / harness / "manifest.json").read_text()
        )
        assert manifest["cli"]["project_discovery"]["instruction_file"] == "AGENTS.md"
    for name in ("CLAUDE.md", "CODEX.md", "CURSOR.md"):
        assert not (REPO / name).exists()
