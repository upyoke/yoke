"""``HC-cursor-hook-events``: the rendered Cursor hook file's wired shape.

Required Cursor event entries are present in
``runtime/harness/cursor/hooks.json`` with the schema version marker, and no
event inside the generation stream is wired. Byte-level render drift is
``HC-harness-substrate-drift``'s job.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List

from yoke_core.engines.doctor_report import (
    DoctorArgs,
    RecordCollector,
    _resolve_repo_root,
)


# Required Cursor-native events in hooks.json. The shell gate rides
# beforeShellExecution; preToolUse matches every tool except Shell; the
# IDE-only events (beforeSubmitPrompt, stop) still render so the IDE surface
# gets them, even though the non-interactive terminal agent never fires them.
# afterAgentThought is required to be ABSENT rather than present: it fires
# inside the token stream, and a hook there breaks the stream whatever it
# replies. See _FORBIDDEN_EVENTS below.
_REQUIRED_EVENTS: tuple[str, ...] = (
    "sessionStart",
    "sessionEnd",
    "beforeSubmitPrompt",
    "beforeShellExecution",
    "afterShellExecution",
    "preToolUse",
    "postToolUse",
    "postToolUseFailure",
    "stop",
)

# Cursor-native events that must carry no hook entry at all. The generation
# stream is held open across a hook on afterAgentThought, and on cursor-agent
# 2026.08.25 even `exit 0` breaks it once per thought until the reconnects run
# out and the run dies as `RetriableError: WritableIterable is closed`.
_FORBIDDEN_EVENTS: tuple[str, ...] = ("afterAgentThought",)

_HOOKS_PATH = Path("runtime/harness/cursor/hooks.json")
def _root() -> Path:
    root = _resolve_repo_root()
    return Path(root) if root else Path(".")


def hc_cursor_hook_events(conn, args: DoctorArgs, rec: RecordCollector) -> None:
    name = "cursor-hook-events"
    desc = "Cursor hooks.json carries the required events and schema version"
    p = _root() / _HOOKS_PATH
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        rec.record(name, desc, "FAIL", f"unreadable {_HOOKS_PATH}: {exc}")
        return
    if data.get("version") != 1:
        rec.record(
            name,
            desc,
            "FAIL",
            f"{_HOOKS_PATH} must declare schema version 1 — Cursor refuses "
            "schema-invalid hook files outright",
        )
        return
    hooks = data.get("hooks") or {}
    missing: List[str] = [
        event
        for event in _REQUIRED_EVENTS
        if not isinstance(hooks.get(event), list) or not hooks.get(event)
    ]
    if missing:
        rec.record(
            name,
            desc,
            "FAIL",
            "missing required hook events: " + ", ".join(missing),
        )
        return
    wired_in_stream = [event for event in _FORBIDDEN_EVENTS if hooks.get(event)]
    if wired_in_stream:
        rec.record(
            name,
            desc,
            "FAIL",
            "hook wired inside the generation stream: "
            + ", ".join(wired_in_stream)
            + " — Cursor holds the stream open across the hook and the run "
            "dies as RetriableError: WritableIterable is closed. Remove the "
            f"entry from {_HOOKS_PATH} and re-render.",
        )
        return
    rec.record(
        name,
        desc,
        "PASS",
        f"all {len(_REQUIRED_EVENTS)} required events present (version 1), "
        f"{len(_FORBIDDEN_EVENTS)} in-stream event unwired",
    )


from yoke_project_checks._declare import (  # noqa: E402
    self_project_checks,
)

PROJECT_HEALTH_CHECKS = self_project_checks(
    (
        "cursor-hook-events",
        "Cursor hooks.json carries required events + schema version",
        hc_cursor_hook_events,
    ),
)
