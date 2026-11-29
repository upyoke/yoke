"""What can open and land reviews for the checkout's ``origin``.

``yoke status`` and Doctor report the same facts: the sign-in the
repository selects (:mod:`yoke_cli.config.repository_sign_in`), and for the
developer's own review tool — ``gh`` for GitHub, ``glab`` for anything else
— whether it is installed, signed in to the host, and can read the project.
Reviews need one of the Yoke GitHub App, ``gh`` or ``glab``; without them a
landing the branch policy sends to review is refused with its recovery.
"""

from __future__ import annotations

import shutil
import urllib.parse
from pathlib import Path
from typing import Any

from yoke_cli.config import repository_sign_in as sign_in
from yoke_contracts.review_request import ReviewHostError


def _can_read(tool: str, host: str, repository: str) -> tuple[bool, str]:
    from yoke_cli.config.provider_cli_api import call

    path = (
        f"repos/{repository}"
        if tool == sign_in.SIGN_IN_GH
        else f"projects/{urllib.parse.quote(repository, safe='')}"
    )
    try:
        status, _answer = call(tool, host, "GET", path)
    except ReviewHostError as exc:
        return False, str(exc)
    if status == 200:
        return True, ""
    return False, f"{tool} api {path} answered HTTP {status}"


def _issue(code: str, message: str, hint: str) -> dict[str, str]:
    return {"severity": "warning", "code": code, "message": message, "hint": hint}


def repository_status(repo_root: Path, *, check_reachability: bool) -> dict[str, Any]:
    """The review sign-in and tool facts for ``repo_root``'s ``origin``."""
    from yoke_cli.config import credentialed_git as cg
    from yoke_cli.config.credentialed_git_command import remote_url

    url = remote_url(str(repo_root), "origin", push=True) if (repo_root / ".git").exists() else ""
    if not url:
        return {"remote": "", "issues": []}
    host, repository = sign_in.host_of(url), sign_in.repository_path(url)
    tool = (
        sign_in.SIGN_IN_GH
        if cg.is_configured_github(url, cg.configured_web_url())
        else sign_in.SIGN_IN_GLAB
    )
    facts: dict[str, Any] = {"installed": shutil.which(tool) is not None}
    report: dict[str, Any] = {
        "remote": f"{host}/{repository}", "tool": tool, tool: facts, "issues": [],
    }
    if not check_reachability:
        return report
    selected = cg.review_sign_in(str(repo_root))
    report["sign_in"] = selected.get("kind") or "none"
    if facts["installed"] and host:
        facts["signed_in"], why = sign_in.provider_signed_in(tool, host)
        facts["can_read"], detail = (
            _can_read(tool, host, repository) if facts["signed_in"] else (False, why)
        )
        if not facts["can_read"]:
            facts["detail"] = detail
    if report["sign_in"] in ("yoke-app", tool):
        return report
    fix = f"`{tool} auth login --hostname {host}`" if facts["installed"] else f"install {tool}"
    report["issues"].append(
        _issue(
            "review_route_unavailable",
            f"no Yoke GitHub App, gh or glab sign-in reaches {host}/{repository}; a "
            "landing its branch policy sends to review is refused here",
            f"{fix}, then rerun `yoke status`",
        )
    )
    return report


def describe(report: dict[str, Any]) -> str:
    """One status line, e.g. ``origin github.com/o/r: review through gh (...)``."""
    if not report.get("remote"):
        return ""
    tool = str(report.get("tool") or "")
    facts = report.get(tool) or {}
    marks = ", ".join(
        f"{label} {'yes' if facts.get(key) else 'no'}"
        for key, label in (("installed", "installed"), ("signed_in", "signed in"),
                           ("can_read", "can read project"))
        if key in facts
    )
    through = report.get("sign_in")
    lead = f"review through {through}" if through else "review sign-in not probed"
    return f"  repository: {report['remote']}: {lead}; {tool}: {marks}"


__all__ = ["describe", "repository_status"]
