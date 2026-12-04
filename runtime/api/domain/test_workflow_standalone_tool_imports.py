"""A workflow step that runs a repository tool by path can import what it needs.

``python3 packages/.../tool.py`` runs from a bare checkout, where no Yoke
package is installed. Every Yoke package the tool imports at module level,
directly or through another Yoke module, must therefore be on that step's
PYTHONPATH (``PYTHONPATH: packages/yoke-contracts/src`` in the step's env, or
an inline ``PYTHONPATH=...`` prefix). A missing root fails the release at
that step with ModuleNotFoundError.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_WORKFLOWS = _ROOT / ".github" / "workflows"
_PACKAGE_ROOTS = {
    "yoke_cli": "packages/yoke-cli/src",
    "yoke_contracts": "packages/yoke-contracts/src",
    "yoke_core": "packages/yoke-core/src",
    "yoke_harness": "packages/yoke-harness/src",
}
_TOOL_RUN = re.compile(r"python3?\s+(?:-\S+\s+)*(packages/[\w./-]+\.py)")
_STEP_START = re.compile(r"^\s*- (?:name|uses|run|id|if):", re.M)
_PYTHONPATH = re.compile(r"PYTHONPATH[:=]\s*[\"']?([^\s\"']+)")


def _module_file(module: str) -> Path | None:
    top = module.split(".", 1)[0]
    root = _PACKAGE_ROOTS.get(top)
    if root is None:
        return None
    base = _ROOT / root / Path(*module.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in tree.body:  # Module level only: a function's import runs lazily.
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return {name for name in found if name.split(".", 1)[0] in _PACKAGE_ROOTS}


def required_roots(tool: Path) -> set[str]:
    """Package source roots ``tool`` needs at import time, transitively."""
    roots: set[str] = set()
    seen: set[Path] = set()
    pending = [tool]
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        for module in _module_level_imports(path):
            roots.add(_PACKAGE_ROOTS[module.split(".", 1)[0]])
            parts = module.split(".")
            for depth in range(1, len(parts) + 1):
                target = _module_file(".".join(parts[:depth]))
                if target is not None:
                    pending.append(target)
    return roots


def _tool_steps() -> list[tuple[str, str, str]]:
    steps = []
    for workflow in sorted(_WORKFLOWS.glob("*.yml")):
        text = workflow.read_text(encoding="utf-8")
        starts = [match.start() for match in _STEP_START.finditer(text)] + [len(text)]
        for match in _TOOL_RUN.finditer(text):
            begin = max((s for s in starts if s <= match.start()), default=0)
            end = min(s for s in starts if s > match.start())
            steps.append((workflow.name, match.group(1), text[begin:end]))
    return steps


def test_every_tool_step_puts_its_imported_packages_on_pythonpath():
    missing = []
    for workflow, tool, step in _tool_steps():
        provided = {
            root.rstrip("/")
            for value in _PYTHONPATH.findall(step)
            for root in value.split(":")
        }
        needed = required_roots(_ROOT / tool)
        if needed - provided:
            missing.append(f"{workflow}: {tool} needs {sorted(needed - provided)}")

    assert missing == [], (
        "add the package source roots to the step's PYTHONPATH "
        f"(PYTHONPATH: packages/yoke-contracts/src): {missing}"
    )


def test_the_guard_finds_the_tools_workflows_run():
    tools = {tool for _, tool, _ in _tool_steps()}

    assert "packages/yoke-core/src/yoke_core/tools/server_image_metadata.py" in tools
    assert "packages/yoke-contracts/src" in required_roots(
        _ROOT / "packages/yoke-core/src/yoke_core/tools/release_tag_validation.py"
    )
