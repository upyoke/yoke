"""Every CLI stdin read goes through the shared reader.

A direct ``sys.stdin.read()`` in a command blocks forever when stdin is a
terminal or the agent harness's own stream; the shared reader in
``yoke_contracts.stdin_input`` refuses those at once. Hook and lint payload
readers are exempt: their harness always writes and closes the payload.
"""

from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_SCANNED = (
    _ROOT / "packages/yoke-cli/src/yoke_cli",
    _ROOT / "packages/yoke-core/src/yoke_core",
    _ROOT / "packages/yoke-contracts/src/yoke_contracts",
)
_READS = {"read", "readline", "readlines"}

# The reader itself, and the payload readers whose harness always closes stdin.
_EXEMPT = {
    "yoke_contracts/stdin_input.py",
    "yoke_cli/commands/adapters/hooks.py",
    "yoke_core/domain/db_error_hook.py",
    "yoke_core/domain/hint_file_line_limit_approach.py",
    "yoke_core/domain/observe_cli.py",
    "yoke_core/domain/observe_pre.py",
    "yoke_core/domain/path_claim_bash_guard.py",
    "yoke_core/domain/path_claim_pre_edit_guard.py",
    # A framed two-way protocol over ssh, not a command's input.
    "yoke_core/tools/self_host_handoff.py",
}


def _exempt(relative: str) -> bool:
    name = relative.rsplit("/", 1)[-1]
    return (
        relative in _EXEMPT
        or relative.startswith("yoke_core/hooks/")
        or (relative.startswith("yoke_core/domain/") and name.startswith("lint_"))
    )


def _is_stdin(node: ast.expr) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "buffer":
        node = node.value
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "stdin"
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )


def _direct_reads(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _READS
        and _is_stdin(node.func.value)
    ]


def test_no_cli_module_reads_stdin_outside_the_shared_reader():
    offenders = []
    for package in _SCANNED:
        for path in sorted(package.rglob("*.py")):
            relative = path.relative_to(package.parent).as_posix()
            if _exempt(relative):
                continue
            offenders += [f"{relative}:{line}" for line in _direct_reads(path)]

    assert offenders == [], (
        "read stdin through yoke_contracts.stdin_input.read_stdin_text or "
        f"read_stdin_bytes: {offenders}"
    )


def test_the_guard_sees_a_direct_read(tmp_path: Path):
    probe = tmp_path / "probe.py"
    probe.write_text("import sys\nvalue = sys.stdin.buffer.read()\n", encoding="utf-8")

    assert _direct_reads(probe) == [2]
