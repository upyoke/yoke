"""What the onboard wizard's Apply does to the checkout for board art.

The operator designs the master map and headers before Apply, but the art can
only be written once Apply has materialized the checkout. So this module owns
the close-out: write ``.yoke/board-art``, rebuild the initial ``BOARD.md``,
and record what happened on the durable apply report. The art is install
output like any other: it stays untracked behind the clone exclude install
wrote for it, and nothing is staged, committed or pushed. Board art the
project already tracks is the project's and is left exactly as it is.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from yoke_contracts.project_contract.board_art.config_paths import (
    board_art_path_for_config,
)

BOARD_ART_STEP_ACTION = "project-write-board-art"


def repo_root_from_report(report: Any, fallback_checkout: str | None) -> Path | None:
    checkout = None
    if isinstance(report, dict):
        onboarding = report.get("project_onboarding")
        if isinstance(onboarding, dict):
            checkout = onboarding.get("checkout")
            if isinstance(checkout, Mapping):
                checkout = checkout.get("path")
    checkout = checkout or fallback_checkout
    if not checkout:
        return None
    return Path(str(checkout)).expanduser()


def board_art_exists(repo_root: str | Path | None) -> bool:
    """Return whether the checkout already has project-local board art."""
    if not repo_root:
        return False
    return board_art_path_for_config(None, repo_root=str(repo_root)).is_file()


def write_board_art(repo_root: Path, word: str, variants: list[Any]) -> dict[str, str]:
    """Write the generated master map + header variants to ``.yoke/board-art``.

    The art replaces the seed ``project install`` recorded, so the install
    manifest's record follows it; otherwise uninstall would mistake Yoke's own
    art for an operator edit and leave it behind. Tracked art is preserved.
    """
    from yoke_cli.project_install.git_boundary import TrackedPaths

    from yoke_cli.project_install.contract_files import write_recorded_contract_file
    from yoke_contracts.project_contract.board_art.config import BLACK, WHITE
    from yoke_contracts.project_contract.board_art.render_seed import (
        _ART_HEADER,
        _master_map_lines,
    )

    root = Path(repo_root).expanduser()
    art_path = board_art_path_for_config(None, repo_root=str(root))
    rel = art_path.relative_to(root).as_posix()
    if TrackedPaths.read(root).covers(rel):
        return {"status": "tracked_preserved", "path": rel}
    parts = [
        _ART_HEADER.format(white=WHITE, black=BLACK),
        "## Master Map",
        "",
        "\n".join(_master_map_lines(word)),
    ]
    for variant in variants:
        parts.extend(("", f"## {variant.kind}", "", variant.text.rstrip()))
    write_recorded_contract_file(root, rel, "\n".join(parts).rstrip() + "\n")
    return {"status": "written", "path": rel}


def record_board_art_done(
    onboarding_report: Any,
    receipt: Mapping[str, Any],
    *,
    report_path: str | None = None,
) -> dict[str, Any]:
    """Record what the board-art step actually did on the durable receipt.

    The apply report finishes before this step runs, so it marks the step
    done from the write plan alone. Writing what the art write did back onto
    the step is what makes the receipt describe the run.
    """
    from yoke_cli.config import onboard_apply_late_steps

    path = apply_report_path(onboarding_report) or report_path
    if not path:
        return {}
    return onboard_apply_late_steps.complete_report_path(
        path,
        action=BOARD_ART_STEP_ACTION,
        detail={
            "board_art_status": str(receipt.get("status") or ""),
            "board_art_path": str(receipt.get("path") or ""),
        },
    )


def mark_board_art_failed(
    onboarding_report: Any,
    exc: BaseException,
    *,
    report_path: str | None = None,
    resume_command: str | None = None,
) -> dict[str, Any]:
    """Mark the board-art step failed on the durable receipt."""
    from yoke_cli.config import onboard_apply_late_steps, onboard_apply_report

    path = apply_report_path(onboarding_report) or report_path
    if not path:
        return {}
    try:
        return onboard_apply_late_steps.fail_report_path(
            path,
            exc,
            action=BOARD_ART_STEP_ACTION,
        )
    except Exception:  # noqa: BLE001 - failure screen can still show root cause
        return {
            "path": path,
            "resume_command": (resume_command or onboard_apply_report.RESUME_COMMAND),
        }


def apply_report_path(onboarding_report: Any) -> str | None:
    summary = (
        onboarding_report.get("apply_report")
        if isinstance(onboarding_report, Mapping)
        else None
    )
    if not isinstance(summary, Mapping):
        return None
    return str(summary.get("path") or "") or None


def rebuild_board(repo_root: Path) -> Path:
    """Rebuild the project's initial BOARD.md and return the written path."""
    from yoke_cli.board import rebuild as board_rebuild_flow

    resolved_repo_root = board_rebuild_flow.resolve_main_repo_root(str(repo_root))
    board_path = board_rebuild_flow.resolve_board_path(resolved_repo_root, None)
    result = board_rebuild_flow.rebuild(
        repo_arg=str(resolved_repo_root),
        force=True,
        emit=False,
    )
    if int(result.exit_code) != 0:
        detail = result.message or f"board rebuild exited with {result.exit_code}"
        raise RuntimeError(detail)
    if not board_path.is_file():
        raise RuntimeError(f"board rebuild did not write {board_path}")
    return board_path


__all__ = [
    "BOARD_ART_STEP_ACTION",
    "apply_report_path",
    "board_art_exists",
    "mark_board_art_failed",
    "rebuild_board",
    "record_board_art_done",
    "repo_root_from_report",
    "write_board_art",
]
