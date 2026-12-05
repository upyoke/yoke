"""The planned bytes of every path an install may write, for its recovery record."""

from __future__ import annotations

import json
from pathlib import Path
import re
import stat
from typing import Any

from yoke_cli.project_install import (
    checkout_gate,
    cursor_permissions,
    settings_permissions,
    settings_status_line,
)
from yoke_cli.project_install.files import sha256_text
from yoke_contracts.platform_links import resolve_links


def state(path: Path) -> str:
    """Name one path's state: absent, a link by its resolved target, or content."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "absent"
    if stat.S_ISLNK(info.st_mode):
        return "link:" + str(resolve_links(path))
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    return sha256_text(path.read_bytes().decode("utf-8"))


def remove_staging_leftovers(root: Path, expected: dict[str, Any]) -> None:
    """Delete untracked temp files a killed atomic write left beside planned paths."""
    for rel in expected:
        target = root / rel
        pattern = re.compile(re.escape("." + target.name) + r"[a-z0-9_]{8}")
        if not target.parent.is_dir():
            continue
        for leftover in target.parent.iterdir():
            if not pattern.fullmatch(leftover.name) or not leftover.is_file():
                continue
            if leftover.is_symlink():
                continue
            tracked = checkout_gate.run_git(
                root, "ls-files", "--", str(leftover.relative_to(root))
            )
            if tracked.returncode == 0 and not tracked.stdout.strip():
                leftover.unlink()


def plan(
    root: Path, bundle: dict[str, Any], prior: dict[str, Any], preflight: dict[str, Any]
) -> dict[str, list[str]]:
    """Use the existing pure planners, including intermediate settings writes."""
    expected: dict[str, set[str]] = {}

    def add(rel: str, content: str | None):
        states = expected.setdefault(rel, {state(root / rel)})
        states.add("absent" if content is None else sha256_text(content))

    def json_state(rel: str, value: Any):
        add(rel, json.dumps(value, indent=2) + "\n")

    for entry in bundle.get("project_contract_files") or []:
        add(entry["path"], entry["content"])
    for entry in bundle.get("strategy_files") or []:
        add(entry["path"], entry["content"])
    team = settings_permissions.team_settings(root)
    local_rel = settings_permissions.CLAUDE_LOCAL_SETTINGS_REL
    payload = settings_permissions._load(root / local_rel)
    permissions = bundle.get("claude_settings_permissions")
    if permissions:
        payload, _ = settings_permissions._plan(
            payload, permissions, prior.get("settings_permissions"), team
        )
        json_state(local_rel, payload)
    status = bundle.get(settings_status_line.MANAGED_STATUS_LINE_KEY)
    if status and (
        settings_status_line._seeds(payload, team)
        or settings_status_line.seeded_here(
            payload, prior.get("settings_status_line"), status
        )
    ):
        payload = dict(payload or {})
        payload["statusLine"] = settings_status_line._validate(status)
        json_state(local_rel, payload)
    for region, _, payload, _ in cursor_permissions._region_plans(
        root, None, preflight["settings_skip"]
    ):
        json_state(region.rel, payload)
    for entry in bundle.get("project_contract_files") or []:
        if entry["path"] != ".yoke/.gitignore":
            continue
        target = root / entry["path"]
        if not target.is_file():
            continue
        text = target.read_text(encoding="utf-8")
        present = {line.strip() for line in text.splitlines() if line.strip()}
        missing = [
            line
            for line in entry["content"].splitlines()
            if line.strip()
            and not line.lstrip().startswith("#")
            and line not in present
        ]
        if missing:
            add(
                entry["path"],
                text
                + ("\n" if text and not text.endswith("\n") else "")
                + "\n".join(missing)
                + "\n",
            )
    return {rel: sorted(states) for rel, states in expected.items()}
