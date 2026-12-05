"""Harness manifests declare machine discovery, never a project instruction file."""

import json
from pathlib import Path


REPO = Path(__file__).resolve().parents[2]


def test_no_harness_manifest_declares_project_discovery_copies():
    for harness in ("claude", "codex", "cursor"):
        manifest = json.loads(
            (REPO / "runtime/harness" / harness / "manifest.json").read_text()
        )
        assert set(manifest["cli"]["discovery"]) == {
            "minimum_engine_version",
            "recovery_doc",
        }
    for name in ("CLAUDE.md", "CODEX.md", "CURSOR.md"):
        assert not (REPO / name).exists()
