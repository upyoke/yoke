"""An installed yoke-core wheel serves Yoke's shipped resources on its own.

The wheel is installed into a fresh environment and every access path runs
there with ``python -I`` from a directory outside any checkout: the served
tree must be the wheel's packaged tree, never this source checkout, and each
shipped resource must match its tracked source byte for byte.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from yoke_contracts.venv_layout import venv_python

from runtime.api.cli.yoke_product_distribution_wheel_test_support import (
    _product_env,
    _run,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

# One representative file per shipped resource family: the rules pointer
# target, the docs root, the skill, every harness's agent roles and manifest,
# the Claude session rules and the doctrine body.
RESOURCES = (
    "docs/public/agents/rules.md",
    "docs/public/index.md",
    ".agents/skills/yoke/SKILL.md",
    "runtime/harness/claude/agents/yoke-engineer.md",
    "runtime/harness/codex/agents/yoke-engineer.toml",
    "runtime/harness/cursor/agents/yoke-engineer.md",
    "runtime/harness/claude/rules/session.md",
    "runtime/harness/claude/manifest.json",
    "runtime/harness/codex/manifest.json",
    "runtime/harness/cursor/manifest.json",
    "runtime/harness/project-rules.md",
)

_PROBE = """
import hashlib, json, sys
from importlib.resources import files
from yoke_contracts.execution_provenance import collect_execution_provenance
from yoke_contracts.install_binding import source_checkout_root
from yoke_core.domain import install_bundle, pack_catalog
from yoke_core.domain.install_bundle_managed import managed_bundle_keys
from yoke_core.tools.container_bundle_validation import verify_project_bundle

resources = json.loads(sys.argv[1])
root = install_bundle.server_tree_root()
packaged = install_bundle.packaged_tree_root()
tree = files("yoke_core.install_bundle_tree")
doctrine = managed_bundle_keys(root)["managed_markdown"]["blocks"]["doctrine"]
loaded = collect_execution_provenance()
# The installed wheel attributes its bundle to the commit it was built from.
bundle = verify_project_bundle(build_sha=loaded.get("source_sha", ""))
print(json.dumps({
    "root": str(root.resolve()),
    "packaged": str(packaged.resolve()),
    "checkout": str(source_checkout_root(install_bundle.__file__)),
    "install_kind": loaded.get("install_kind"),
    "agents_md": (root / "AGENTS.md").exists(),
    "digests": {
        rel: hashlib.sha256((root / rel).read_bytes()).hexdigest()
        for rel in resources
    },
    "resource_digests": {
        rel: hashlib.sha256(tree.joinpath(rel).read_bytes()).hexdigest()
        for rel in resources
    },
    "doctrine": doctrine,
    "bundle_doctrine": bundle["managed_markdown"]["blocks"]["doctrine"],
    "packs": [d["slug"] for d in pack_catalog.list_pack_descriptors()],
}))
"""


def _digest(rel: str) -> str:
    return hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()


def test_installed_wheel_serves_shipped_resources_without_a_checkout(
    tmp_path: Path,
    product_venv: Path,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    machine_home = tmp_path / "home" / ".yoke"
    machine_home.mkdir(parents=True)
    env = _product_env(machine_home=machine_home, venv_dir=product_venv)
    env.pop("YOKE_SERVER_TREE_ROOT", None)

    result = _run(
        [str(venv_python(product_venv)), "-I", "-c", _PROBE, json.dumps(RESOURCES)],
        cwd=outside,
        env=env,
        timeout=180,
    )
    probe = json.loads(result.stdout.strip().splitlines()[-1])

    assert probe["root"] == probe["packaged"]
    assert probe["checkout"] == "None"
    assert probe["install_kind"] == "installed_wheel"
    assert not Path(probe["root"]).is_relative_to(REPO_ROOT.resolve())
    assert probe["agents_md"] is False
    expected = {rel: _digest(rel) for rel in RESOURCES}
    assert probe["digests"] == expected
    assert probe["resource_digests"] == expected
    rules = (REPO_ROOT / "runtime/harness/project-rules.md").read_text("utf-8")
    assert probe["doctrine"] == probe["bundle_doctrine"] == rules.strip("\n")
    assert probe["packs"] == sorted(
        path.name for path in (REPO_ROOT / "packs").iterdir()
        if (path / "pack.json").is_file()
    )
