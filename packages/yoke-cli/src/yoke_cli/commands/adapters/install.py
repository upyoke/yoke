"""Project-install adapters for the ``yoke`` CLI.

``yoke project install`` installs and repairs, and ``yoke project uninstall``
removes, the project-local operating layer into an external project repo, leaving its
Git index, HEAD, refs, remotes and tracked files alone. Yoke
source checkout setup lives under ``yoke dev setup``. Sibling of
:mod:`yoke_cli.commands.adapters.config_write`: these run the domain functions
in-process on this machine (the repo lives here), printing the report
JSON. Env selection rides the CLI's global ``--env`` flag, which exports
``YOKE_ENV`` around dispatch.
"""

from __future__ import annotations
import json

import argparse
from yoke_cli.transport.human_values import write_local
from typing import List

from yoke_cli.commands._helpers import (
    parse_or_usage_error,
)
from yoke_contracts.machine_config.reader import MachineConfigError
from yoke_cli.config.writer import MachineConfigWriteError
from yoke_cli.project_install import runner as project_install_runner
from yoke_contracts.project_contract.install_error import ProjectInstallError
from yoke_contracts.machine_config.schema import MachineConfigContractError

PROJECT_INSTALL_USAGE = (
    "yoke project install [REPO_ROOT] [--project-id N] [--config PATH] [--json]"
)
INSTALL_DESCRIPTION = (
    "Write the project's operating layer into this checkout. Only paths Git "
    "does not track are written; tracked files, including a layer an earlier "
    "install committed, stay as they are. New files are kept out of git "
    "status through the clone's .git/info/exclude. Nothing is staged, "
    "committed, fetched or pushed, so any branch or dirty tree is fine."
)
PROJECT_UNINSTALL_USAGE = (
    "yoke project uninstall [REPO_ROOT] [--config PATH] [--remove-lanes] [--check] [--json]"
)


def _install_parser(prog: str, usage: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        prog=prog,
        usage=usage,
        description=INSTALL_DESCRIPTION,
    )
    _add_root_and_config(parser)
    parser.add_argument(
        "--project-id",
        dest="project_id",
        type=int,
        default=None,
        metavar="N",
        help="Project id; default: the checkout's mapped project.",
    )
    parser.add_argument(
        "--json", dest="json_mode", action="store_true", help="Print JSON output."
    )
    return parser


def _add_root_and_config(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "repo_root",
        nargs="?",
        default=None,
        metavar="REPO_ROOT",
        help="Project repo root (default: the current directory).",
    )
    parser.add_argument(
        "--config",
        dest="config_path",
        default=None,
        metavar="PATH",
        help="Machine config file to use.",
    )


def project_install(args: List[str]) -> int:
    parsed = parse_or_usage_error(
        _install_parser("yoke project install", PROJECT_INSTALL_USAGE),
        args,
        PROJECT_INSTALL_USAGE,
    )
    if parsed is None:
        return 2
    return _run(
        lambda: _project_install_domain().install(
            parsed.repo_root,
            project_id=parsed.project_id,
            config_path=parsed.config_path,
        ),
        json_mode=parsed.json_mode,
        config_path=parsed.config_path,
    )


def project_uninstall(args: List[str]) -> int:
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        prog="yoke project uninstall",
        usage=PROJECT_UNINSTALL_USAGE,
        description="Remove this checkout's installed layer, installer-owned registration and the exact folder trust Yoke recorded writing. Only untracked files Yoke wrote are removed; files Git tracks stay, and nothing is staged or committed. Trust Yoke did not write is left alone; trust edited after Yoke wrote it stays and is reported. Shared or unproven registration stays with a reason and recovery, and the manifest stays for retry. Credentials, shared tools and server history stay intact.",
    )
    _add_root_and_config(parser)
    parser.add_argument(
        "--remove-lanes",
        action="store_true",
        help="Remove this project's clean Yoke lane worktrees first (their branches stay); without it an open lane refuses before anything changes.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Print exactly what this uninstall would do (every removal, preservation, warning, refusal and outcome) and change nothing; it exits nonzero only on a refusal.",
    )
    parser.add_argument(
        "--json", dest="json_mode", action="store_true", help="Print JSON output."
    )
    parsed = parse_or_usage_error(parser, args, PROJECT_UNINSTALL_USAGE)
    if parsed is None:
        return 2
    domain = _project_install_domain()
    return _run(
        lambda: domain.uninstall(
            parsed.repo_root,
            config_path=parsed.config_path,
            remove_lanes=parsed.remove_lanes,
            check=parsed.check,
        ),
        json_mode=parsed.json_mode,
        config_path=parsed.config_path,
    )


def _run(operation, *, json_mode: bool = False, config_path=None) -> int:
    import sys

    try:
        result = operation()
    except _install_errors() as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    setup = None
    if result.get("project_id") and result.get("operation") == "install":
        from yoke_cli.config.setup_facts_summary import read_project

        setup = read_project(
            result["repo_root"], project=result["project_id"], config_path=config_path
        )
        result["next_action"] = setup["next_action"]
    if json_mode:
        if setup is not None:
            result["setup_summary"] = setup["lines"]
        print(json.dumps(result, indent=2))
    else:
        write_local(result, sys.stdout)
        if setup:
            print("\n".join(setup["lines"]))
    # A check previews a partial outcome; only a refusal makes it fail.
    if result.get("outcome") == "partial" and result.get("operation") != "uninstall-check":
        return 1
    return 0


def _project_install_domain():
    return project_install_runner


def _install_errors():
    return (
        ProjectInstallError,
        MachineConfigError,
        MachineConfigContractError,
        MachineConfigWriteError,
    )


__all__ = [
    "PROJECT_INSTALL_USAGE",
    "PROJECT_UNINSTALL_USAGE",
    "project_install",
    "project_uninstall",
]
