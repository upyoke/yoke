"""Startup orientation for project and outside-project top-level sessions.

The client composes context from shipped packages, hook identity and local
checkout facts. It needs neither runtime source imports nor database access,
so orientation remains available when the control plane is unreachable.

Orientation carries identity, checkout, the shipped agent-rules pointer and
machine advisories, then pointers for remaining questions; full packets
would exceed harness inline budgets.
"""

from __future__ import annotations
from yoke_contracts.runtime_ports.identity import get_identity
from yoke_contracts.runtime_ports.operating_layer_drift import get_operating_layer_drift
from yoke_contracts.runtime_ports.operator_cli_release_follow import get_operator_cli_release_follow
from yoke_contracts.runtime_ports.setup_facts_summary import get_setup_facts_summary

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from yoke_contracts.hook_runner.bash_paths import native_client_path
from yoke_contracts.hook_runner.chain_registry import (
    session_orientation_event,
    session_orientation_events,
    session_orientation_redelivery_events,
)
from yoke_contracts.agent_rules_pointer import rules_pointer_line, shipped_rules_path
from yoke_contracts.hook_inline_context import INLINE_CONTEXT_BYTES
from yoke_core.domain.session_orientation_delivery import (
    claim_orientation_attempt,
    confirm_orientation_delivery,
    reset_orientation_delivery,
    resets_orientation,
    settle_orientation_attempt,
)


ORIENTATION_HEADING = "## Yoke Orientation"

# Stderr marker for an orientation block that reaches its session late,
# named like the hook runner's other degradation markers so one grep finds
# every startup the operator's machine did not deliver cleanly.
ORIENTATION_REDELIVERED_MARKER = "YOKE_ORIENTATION_REDELIVERED"

# Local-universe evaluation receives client-composed context through
# ``RunControls.payload_extra``. Cursor's lifecycle dispatcher reads this
# marker so it consumes the shared body directly only when no client body is
# already waiting to be merged into its SessionStart reply.
CLIENT_ORIENTATION_PRESENT_KEY = "_yoke_client_orientation_present"
SETUP_LINES_KEY = "_yoke_setup_lines"
REQUIRED_LINES_KEY = "_yoke_required_lines"
_GLOBAL_CONTEXT_KEY = "_yoke_global_orientation"

_GIT_TIMEOUT_S = 5


def _text(payload: dict[str, Any], name: str) -> str:
    value = payload.get(name)
    return "" if value is None else str(value)


def _git_line(root: Path, args: list[str]) -> str:
    """Return one line of ``git`` output, or ``""`` on any failure.

    Orientation is best-effort context, never a gate: a project that is
    not a git checkout, or a machine with no ``git``, still gets the rest.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_S,
        )
    except (subprocess.SubprocessError, OSError):
        return ""
    if result.returncode != 0:
        return ""
    return result.stdout.rstrip("\n").strip()


def _operating_layer_advisory(root: Path) -> str:
    """One refresh notice when tracked project teaching predates this engine."""
    try:
        import yoke_core
        from yoke_contracts.engine_version import installed_engine_version
        compare_installed_layer = get_operating_layer_drift().compare_installed_layer
        refresh_command = get_operating_layer_drift().refresh_command

        comparison = compare_installed_layer(
            root,
            running_version=installed_engine_version(),
            running_module_file=str(yoke_core.__file__ or ""),
        )
    except Exception:  # noqa: BLE001 — startup orientation must fail open
        return ""
    if comparison is None or not comparison.layer_is_behind:
        return ""
    release = comparison.receipt.source_engine_release
    command = refresh_command(comparison.receipt.project_root)
    return (
        f"Yoke operating layer {release} is behind the running engine; "
        f"refresh it with `{command}`."
    )


def _advisory_lines(root: Path) -> list[str]:
    """Machine-local advisories, composed on the machine running this hook."""
    from yoke_core.domain.main_agent_packet import (
        render_install_advisory_block,
        render_interpreter_advisory_block,
    )

    lines: list[str] = []
    refresh_skip_lines = get_operator_cli_release_follow().refresh_skip_lines

    for block in (
        _operating_layer_advisory(root),
        "\n".join(refresh_skip_lines()),
        render_interpreter_advisory_block(),
        render_install_advisory_block(),
    ):
        if block:
            lines.extend([block, ""])
    return lines


def _startup_block_lines() -> list[str]:
    """The main-session startup block delivered with session orientation.

    Orientation already leads with the machine-local advisories, and it is
    delivered once per session, so the block omits them here rather than
    repeating the same interpreter note further down the same delivery.
    """
    from yoke_core.domain.main_agent_packet import render_main_agent_block

    block = render_main_agent_block(include_advisories=False)
    return ["", block] if block else []


def render_orientation(
    payload: dict[str, Any], root: Path, worktree: Optional[Path] = None
) -> str:
    """Render the orientation block for one session, or ``""``.

    ``payload`` is the raw hook payload; ``root`` is the installed project
    that owns setup and rules. Branch and commit come from ``worktree``, the
    Git checkout the session runs in (default ``root``). Returns ``""``
    without a session id, since every instruction is keyed to it.
    """
    session_id = _text(payload, "session_id")
    if not session_id or session_id == "unknown":
        return ""
    if payload.get(_GLOBAL_CONTEXT_KEY):
        from yoke_core.domain.global_orientation import render_global_orientation

        return render_global_orientation(
            session_id, root, required_lines=payload.get(REQUIRED_LINES_KEY, [])
        )
    lines: list[str] = _advisory_lines(root)
    rules = shipped_rules_path()
    pointer = [rules_pointer_line(rules)] if rules else []
    # Advisories and the rules pointer ride on top of the 1200-byte budget.
    reserved = sum(len(line.encode()) + 1 for line in [*lines, *pointer])
    lines.extend(
        [
            ORIENTATION_HEADING,
            "",
            f"Your Session: {session_id}",
            "",
            f"Root: {root}",
            *pointer,
        ]
    )
    lines.extend(payload.get(REQUIRED_LINES_KEY) or [])
    checkout = worktree or root
    branch = _git_line(checkout, ["branch", "--show-current"])
    branch_lines = [f"Current branch: {branch}"] if branch else []
    # One commit, not three: this block rides the inline hook channel (Codex
    # caps it at 2,500 bytes) behind the required teaching.
    commits = _git_line(checkout, ["log", "--oneline", "-1"])
    commit_lines = ["", "Recent commit:", commits] if commits else []
    tail: list[str] = []
    tail.extend(_startup_block_lines())
    # Branches and commit subjects are unbounded: drop optional Git context
    # before it crowds required lines out of the smallest harness channel.
    budget = min(1200 + reserved, min(INLINE_CONTEXT_BYTES.values()))
    from yoke_core.domain.session_orientation_setup import render_with_setup

    return render_with_setup(
        lines,
        [branch_lines + commit_lines, branch_lines, []],
        tail,
        [
            line
            for line in payload.get(SETUP_LINES_KEY, [])
            if "setup_project_unbound" in line
        ],
        budget,
    )


def orientation_for_hook(
    event_name: str,
    stdin_data: str,
    *,
    deadline_monotonic: float,
    cursor: bool = False,
) -> Optional[str]:
    """Return orientation context for one harness startup event, or ``None``.

    The single entry point the hook adapter calls. Returns ``None`` — never
    raises — for every case that is not a startup event worth orienting:
    the wrong event, an unparseable payload, a session already oriented, or
    any unexpected failure. Hook delivery must not break the calling agent,
    so orientation degrades to silence. A cwd outside every project gets
    :mod:`yoke_core.domain.global_orientation` instead of the project block.
    """
    try:
        block = _orientation_for_hook(event_name, stdin_data, deadline_monotonic, cursor)
    except Exception:
        block = None
    if not block:
        settle_orientation_attempt()  # nothing composed: free the claim now
    return block


def _orientation_for_hook(
    event_name: str,
    stdin_data: str,
    deadline_monotonic: float,
    cursor: bool,
) -> Optional[str]:
    from yoke_core.domain.json_helper import loads_text

    identity = get_identity()
    executor = identity.detect_executor()
    surface = identity.cursor_surface_entrypoint() if cursor else ""
    startup_event = session_orientation_event(
        cursor=cursor, executor=executor, surface=surface, platform=sys.platform,
    )
    if event_name not in session_orientation_events(cursor=cursor, executor=executor):
        return None
    payload = loads_text(stdin_data) if stdin_data else None
    if not isinstance(payload, dict):
        return None
    if executor == "codex" and event_name == startup_event:
        if payload.get("source") == "startup" and not payload.get("transcript_path"):
            return None
    if cursor:
        from yoke_core.domain.session_orientation_cursor import get_cursor_payload

        adapter = get_cursor_payload()

        payload = adapter.parse_payload(stdin_data)
        if adapter.is_folded_cursor_session(payload):
            return None
        session_id = (
            _text(payload, "container_session_id")
            or _text(payload, "session_id")
            or adapter.resolve_session_id(stdin_data)
        )
        cwd = adapter.resolve_root(stdin_data)
        if session_id:
            payload["session_id"] = session_id
    else:
        session_id = _text(payload, "session_id")
        cwd = _text(payload, "cwd")
    if not session_id or session_id == "unknown" or not cwd:
        return None
    if resets_orientation(event_name, payload):
        reset_orientation_delivery(session_id)
    if event_name != startup_event and event_name not in (
        session_orientation_redelivery_events(cursor=cursor)
    ):
        return None
    lost_earlier = claim_orientation_attempt(session_id, deadline_monotonic)
    if lost_earlier is None:
        return None
    block = render_scoped_orientation(payload, Path(cwd))
    if not block or not lost_earlier:
        return block or None
    return _announce_redelivery(session_id, event_name) + block


def render_scoped_orientation(payload: dict[str, Any], cwd: Path) -> str:
    """Select setup facts and teaching from the actual project boundary."""
    try:
        native = Path(native_client_path(str(cwd))) if os.name == "nt" else cwd
        checkout: Optional[Path] = native.resolve()
    except OSError:
        checkout = None
    root = _project_root(checkout) if checkout else None
    if root is None:
        return render_orientation({**payload, _GLOBAL_CONTEXT_KEY: True}, cwd)
    setup = get_setup_facts_summary().orientation_lines(root)
    context = {**payload, _GLOBAL_CONTEXT_KEY: False, SETUP_LINES_KEY: setup}
    return render_orientation(context, root, checkout)


def _project_root(current: Path) -> Optional[Path]:
    """Walk up from resolved *current* to the checkout owning the Yoke install.

    Project installs have a local ``.yoke`` directory; the machine's own
    state directory must never turn its home and children into a project.
    """
    from yoke_contracts.machine_config.paths import yoke_home

    machine_state = yoke_home().resolve()
    for candidate in (current, *current.parents):
        marker = candidate / ".yoke"
        if marker.is_dir() and marker.resolve() != machine_state:
            return candidate
    return None


def _announce_redelivery(session_id: str, event_name: str) -> str:
    """Warn the operator about a missed orientation; label it for the agent.

    A session that started without its bearings is otherwise invisible: the
    block simply never appeared, and nothing later says so. The stderr line
    names the miss where the operator reads hook output, and the returned
    line tells the agent why its orientation is arriving mid-session rather
    than at startup.
    """
    sys.stderr.write(
        f"WARNING: {ORIENTATION_REDELIVERED_MARKER}: session {session_id} "
        "started without its orientation block; delivering it on "
        f"{event_name}.\n"
    )
    return (
        "NOTE: this session's startup orientation did not reach it. "
        "Delivering it now.\n\n"
    )


__all__ = [
    "CLIENT_ORIENTATION_PRESENT_KEY",
    "ORIENTATION_HEADING",
    "ORIENTATION_REDELIVERED_MARKER",
    "confirm_orientation_delivery",
    "orientation_for_hook",
    "render_orientation",
    "render_scoped_orientation",
    "settle_orientation_attempt",
]
