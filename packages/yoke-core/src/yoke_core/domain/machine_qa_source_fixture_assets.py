"""Closed source-checkout programs used by Machine QA fixtures."""

STARTUP_MARKER_ASSERTION_SCRIPT = r"""from pathlib import Path
import sys

marker = sys.argv[1]
expected = int(sys.argv[2])
for raw_path in sys.argv[3:]:
    text = Path(raw_path).read_text(encoding="utf-8")
    if text.count(marker) != expected:
        raise SystemExit(1)
"""


SOURCE_CHECKOUT_ASSERTION_SCRIPT = r"""from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

from yoke_contracts.project_contract.install_manifest import install_manifest_path

root = Path(sys.argv[1])
report_path = Path(sys.argv[2])
expected_origin = sys.argv[3]
expected_branch = sys.argv[4]


def require(condition):
    if not condition:
        raise SystemExit(1)


report = json.loads(report_path.read_text(encoding="utf-8"))
require(report.get("applied") is True)
require((root / "pyproject.toml").is_file())
require((root / "packages").is_dir())
require((root / "runtime").is_dir())
require(
    subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        text=True,
    ).strip()
    == "true"
)
require(
    len(
        subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            text=True,
        ).strip()
    )
    >= 7
)
require(
    subprocess.check_output(
        ["git", "-C", str(root), "remote", "get-url", "origin"],
        text=True,
    ).strip()
    == expected_origin
)
require(
    subprocess.check_output(
        ["git", "-C", str(root), "branch", "--show-current"],
        text=True,
    ).strip()
    == expected_branch
)
for relative in (
    ".claude/agents",
    ".claude/rules",
    ".claude/settings.json",
    ".claude/skills/yoke",
    ".codex/agents",
    ".codex/hooks.json",
    ".cursor/agents",
    ".cursor/hooks.json",
    ".yoke/docs",
    ".yoke/harness",
):
    require(not os.path.lexists(root / relative))
manifest = json.loads(install_manifest_path(root).read_text(encoding="utf-8"))
require(manifest.get("mode") == "source-link")
require(all(hook.name.endswith(".sample") for hook in (root / ".git" / "hooks").glob("*")))
"""


SOURCE_LINK_MODULE = r"""from __future__ import annotations

import json
from pathlib import Path

from yoke_contracts.project_contract.install_manifest import install_manifest_path


def install_source_link(repo_root, operation="install"):
    root = Path(repo_root)
    manifest = {
        "manifest_schema": 1,
        "yoke_version": "source-dev-recipe",
        "mode": "source-link",
        "contract_files": {},
    }
    manifest_path = install_manifest_path(root)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "operation": operation,
        "mode": "source-link",
        "repo_root": str(root),
        "yoke_version": manifest["yoke_version"],
        "source": "in-checkout",
        "actions": [],
        "contract_files_written": 0,
        "contract_files_existing": 0,
        "contract_files_adopted": 0,
        "manifest": str(manifest_path),
        "machine_config_newly_registered": False,
        "warnings": [],
    }
"""


__all__ = [
    "SOURCE_CHECKOUT_ASSERTION_SCRIPT",
    "SOURCE_LINK_MODULE",
    "STARTUP_MARKER_ASSERTION_SCRIPT",
]
