"""Render the shipped project rules into this repo's root AGENTS.md block.

``runtime/harness/project-rules.md`` is the authored doctrine body every
managed project's AGENTS.md block carries; the wheel ships it and the install
bundle serves it. This checkout's own root ``AGENTS.md`` carries the same
block, rendered here byte-for-byte as ``yoke project install`` would write it,
so the repo keeps dogfooding the installed rules while the wheel build reads
no repo-root file. Content outside the managed markers stays authored.

Nested generated families (feedback directive, user writing, read recipe)
render into the source file; this family runs after them and copies the
result.

CLI: ``python3 -m yoke_core.tools.render_project_rules_block
                [--check] [--target-root PATH]``
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from typing import Sequence

from yoke_contracts.project_contract.managed_block import block_span, render_block
from yoke_core.domain.agents_render_workspace import resolve_target_root_for_cli
from yoke_core.domain.install_bundle import InstallBundleError
from yoke_core.domain.install_bundle_managed import doctrine_body
from yoke_core.domain.install_bundle_sources import PROJECT_RULES_SOURCE
from yoke_core.domain.workspace_authority import (
    assert_target_under_session_work_authority,
)
from yoke_core.tools.generated_block_render import (
    FileRenderOutcome,
    RenderResult,
    format_drift_summary,
)

__all__ = (
    "INVENTORY",
    "REPAIR_COMMAND",
    "SOURCE",
    "format_drift_summary_for_family",
    "render",
)

SOURCE: str = PROJECT_RULES_SOURCE
INVENTORY: tuple[str, ...] = ("AGENTS.md",)
REPAIR_COMMAND: str = "python3 -m yoke_core.tools.render_project_rules_block"


def render(target_root: pathlib.Path, *, check: bool = False) -> RenderResult:
    """Rewrite each inventory file's managed block from :data:`SOURCE`.

    A missing source, missing target or missing managed block is a hard
    failure: this family is the only path the root rules reach the repo.
    """
    changed: list[FileRenderOutcome] = []
    unchanged: list[FileRenderOutcome] = []
    errors: list[str] = []
    try:
        block = render_block(doctrine_body(target_root / SOURCE))
    except InstallBundleError as exc:
        return RenderResult((), (), (), (), (f"{SOURCE}: {exc}",))
    for rel in INVENTORY:
        path = target_root / rel
        if not path.is_file():
            errors.append(f"{rel}: file is missing; restore it from git")
            continue
        original = path.read_text(encoding="utf-8")
        span = block_span(original)
        if span is None:
            errors.append(
                f"{rel}: no complete YOKE MANAGED BLOCK marker pair; restore "
                "the markers from git"
            )
            continue
        start, end = span
        rewritten = original[:start] + block + original[end:]
        if rewritten == original:
            unchanged.append(FileRenderOutcome(path=rel, state="unchanged"))
            continue
        changed.append(FileRenderOutcome(path=rel, state="rendered"))
        if not check:
            assert_target_under_session_work_authority(path)
            path.write_text(rewritten, encoding="utf-8")
    return RenderResult(tuple(changed), tuple(unchanged), (), (), tuple(errors))


def format_drift_summary_for_family(result: RenderResult, *, check: bool) -> str:
    """Render this family's drift summary, naming its repair command."""
    return format_drift_summary(
        result,
        check=check,
        family_label="project-rules",
        repair_command=REPAIR_COMMAND,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="render_project_rules_block",
        description=(
            f"Render {SOURCE} into the root AGENTS.md managed block. Use "
            "--check in CI to fail on drift."
        ),
    )
    parser.add_argument("--check", action="store_true", help="Report drift only.")
    parser.add_argument("--target-root", default=None, help="Repo root to render.")
    args = parser.parse_args(argv)
    try:
        target_root = resolve_target_root_for_cli(args.target_root)
    except RuntimeError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    result = render(target_root, check=args.check)
    summary = format_drift_summary_for_family(result, check=args.check)
    if summary:
        sys.stderr.write(summary)
    if not result.ok or (args.check and result.changed):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
