"""Versioned harness capability facts used to compute messageability."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

from yoke_contracts.executor_labels import (
    KNOWN_SURFACE_LABELS,
    canonical_harness_id,
    surface_alias,
)


InterfaceClass = Literal["supported", "private", "none"]
#: Who may resume a session on this surface. ``native`` means Yoke may
#: drive the harness's own resume; ``operator`` means only the person
#: sitting in front of it may, because resuming an open desktop window
#: headlessly forks the transcript they are reading — the woken turns
#: land in a copy of the conversation the app only shows on refresh, and
#: the next sentence they type continues the branch they can see.
WakeAuthority = Literal["native", "operator"]
#: The hook event that ends a turn on this surface. ``Stop`` is the normal
#: turn-end hook. ``SessionEnd`` names a surface whose native fires no turn-end
#: hook at all, so its process exit is the turn end: Cursor's print mode (every
#: relay launch and resume) fires ``sessionEnd`` with ``reason: completed`` when
#: the turn finishes and never fires ``stop``.
TurnEndEvent = Literal["Stop", "SessionEnd"]
CURSOR_LIVENESS_PROCESS_NAMES = ("cursor-agent", "cursor")
_SUPERVISED_NATIVE_CREATE_TIMEOUT_SECONDS = 180
#: Manifests name ``failed_tool_event`` only where it differs from this.
DEFAULT_FAILED_TOOL_EVENT = "PostToolUseFailure"


@dataclass(frozen=True)
class SessionSurfaceCapability:
    minimum_version: str
    inject_events: tuple[str, ...]
    create: InterfaceClass
    message_active: InterfaceClass
    message_idle: InterfaceClass
    message_stopped: InterfaceClass
    stop_denial_continuation: InterfaceClass = "supported"
    relay_stop_denial_continuation: InterfaceClass = "supported"
    liveness_process_names: tuple[str, ...] = ()
    wake_authority: WakeAuthority = "native"
    native_create_timeout_seconds: int | None = None
    turn_end_event: TurnEndEvent = "Stop"
    windows_orientation_event: Literal["UserPromptSubmit"] | None = None
    #: The hook event a tool call that exits non-zero fires. A watch that
    #: yields to waiting messages ends its call that way, so its messages
    #: arrive with it only where this event is also in ``inject_events``.
    failed_tool_event: str = DEFAULT_FAILED_TOOL_EVENT

    def to_json(self) -> dict[str, object]:
        payload = asdict(self)
        payload["inject_events"] = list(self.inject_events)
        payload["liveness_process_names"] = list(self.liveness_process_names)
        if self.native_create_timeout_seconds is None:
            payload.pop("native_create_timeout_seconds")
        if self.windows_orientation_event is None:
            payload.pop("windows_orientation_event")
        if self.failed_tool_event == DEFAULT_FAILED_TOOL_EVENT:
            payload.pop("failed_tool_event")
        return payload


SESSION_SURFACE_CAPABILITIES: dict[str, SessionSurfaceCapability] = {
    "claude-cli": SessionSurfaceCapability(
        "2.1.238",
        ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure"),
        "supported",
        "private",
        "private",
        "supported",
        native_create_timeout_seconds=_SUPERVISED_NATIVE_CREATE_TIMEOUT_SECONDS,
    ),
    "claude-desktop": SessionSurfaceCapability(
        "1.32885.1",
        ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure"),
        "none",
        "private",
        "private",
        "none",
        wake_authority="operator",
    ),
    "claude-vscode": SessionSurfaceCapability(
        "2.1.238",
        ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure"),
        "none",
        "supported",
        "private",
        "none",
    ),
    "codex-cli": SessionSurfaceCapability(
        "0.148.0-alpha.15",
        (
            "SessionStart",
            "UserPromptSubmit",
            "PreToolUse",
            "PermissionRequest",
            "PostToolUse",
        ),
        "supported",
        "none",
        "none",
        "supported",
        relay_stop_denial_continuation="none",
        liveness_process_names=("codex",),
        failed_tool_event="PostToolUse",
    ),
    "codex-desktop": SessionSurfaceCapability(
        "26.814.41407",
        (
            "SessionStart",
            "UserPromptSubmit",
            "PreToolUse",
            "PermissionRequest",
            "PostToolUse",
        ),
        "none",
        "none",
        "none",
        "none",
        relay_stop_denial_continuation="none",
        wake_authority="operator",
        failed_tool_event="PostToolUse",
    ),
    "codex-vscode": SessionSurfaceCapability(
        "0.148.0-alpha.15",
        (
            "SessionStart",
            "UserPromptSubmit",
            "PreToolUse",
            "PermissionRequest",
            "PostToolUse",
        ),
        "none",
        "supported",
        "none",
        "none",
        failed_tool_event="PostToolUse",
    ),
    "cursor-cli": SessionSurfaceCapability(
        "2026.08.11",
        ("SessionStart", "PostToolUse"),
        "supported",
        "none",
        "supported",
        "supported",
        stop_denial_continuation="none",
        relay_stop_denial_continuation="none",
        liveness_process_names=CURSOR_LIVENESS_PROCESS_NAMES,
        native_create_timeout_seconds=_SUPERVISED_NATIVE_CREATE_TIMEOUT_SECONDS,
        turn_end_event="SessionEnd",
    ),
    "cursor-desktop": SessionSurfaceCapability(
        "3.17.8",
        # The IDE fires no sessionStart for the first chat in a new window;
        # its beforeSubmitPrompt reply carries additional_context (measured
        # on 3.25.6, YOK-5126), so the prompt event can still orient it.
        ("SessionStart", "UserPromptSubmit", "PostToolUse"),
        "none",
        "none",
        "none",
        "none",
        stop_denial_continuation="none",
        relay_stop_denial_continuation="none",
        wake_authority="operator",
        windows_orientation_event="UserPromptSubmit",
    ),
}

if set(SESSION_SURFACE_CAPABILITIES) != set(KNOWN_SURFACE_LABELS):
    raise RuntimeError("session-control capability facts must cover every surface")


def capability_for_surface(surface: str | None) -> SessionSurfaceCapability | None:
    return SESSION_SURFACE_CAPABILITIES.get(str(surface or ""))


def surface_wake_authority(surface: str | None) -> WakeAuthority:
    """Return who may resume one surface: Yoke natively, or its operator.

    A surface nobody has declared reads ``native``, because every other
    refusal in this contract already covers an unknown surface; this fact
    exists to name the declared exception, not to invent a second one.
    """
    capability = capability_for_surface(surface)
    return capability.wake_authority if capability is not None else "native"


def native_wake_supported(surface: str | None, origin: str | None) -> bool:
    """Whether Yoke launched this session and its surface permits a resume."""
    return origin == "yoke" and surface_wake_authority(surface) == "native"


def operator_wake_instruction(
    surface: str | None, display_name: str | None = None
) -> str:
    """The one sentence every surface teaches about an operator-woken wake."""
    return (
        f"Yoke never resumes {display_name or 'a ' + (surface or 'desktop') + ' session'}: a native resume "
        "would take over a conversation its operator controls. The message stays "
        "pending and is delivered the moment the operator types anything in "
        "that chat, so ask them to open it and type."
    )


def native_create_timeout_seconds(surface: str | None) -> int | None:
    """Return the manifest-owned soft create bound for one native surface."""
    capability = capability_for_surface(surface)
    return capability.native_create_timeout_seconds if capability else None


def _capabilities_for_executor(
    executor: str | None,
) -> tuple[SessionSurfaceCapability, ...]:
    direct = capability_for_surface(executor)
    if direct is not None:
        return (direct,)
    try:
        harness_id = canonical_harness_id(executor)
    except ValueError:
        return ()
    prefix = "claude-" if harness_id == "claude-code" else f"{harness_id}-"
    return tuple(
        capability
        for surface, capability in SESSION_SURFACE_CAPABILITIES.items()
        if surface.startswith(prefix)
    )


def _surface_for_context(
    executor: str | None,
    surface: str | None,
) -> str | None:
    alias = surface_alias(surface)
    if alias is not None:
        return alias
    token = str(surface or "").strip().lower().replace("_", "-")
    if token not in {"cli", "desktop", "vscode"}:
        return None
    try:
        harness_id = canonical_harness_id(executor)
    except ValueError:
        return None
    prefix = "claude" if harness_id == "claude-code" else harness_id
    candidate = f"{prefix}-{token}"
    return candidate if candidate in SESSION_SURFACE_CAPABILITIES else None


def _capabilities_for_context(
    executor: str | None,
    surface: str | None,
) -> tuple[SessionSurfaceCapability, ...]:
    resolved = _surface_for_context(executor, surface)
    if resolved is not None:
        return (SESSION_SURFACE_CAPABILITIES[resolved],)
    return _capabilities_for_executor(executor)


def stop_denial_continuation_supported(
    executor: str | None,
    surface: str | None = None,
    *,
    relay_launched: bool = False,
) -> bool:
    """Whether denying Stop can make this session continue the same turn."""
    capabilities = _capabilities_for_context(executor, surface)
    return not capabilities or all(
        capability.stop_denial_continuation == "supported"
        and (
            not relay_launched
            or capability.relay_stop_denial_continuation == "supported"
        )
        for capability in capabilities
    )


def turn_end_events(
    executor: str | None,
    surface: str | None = None,
) -> frozenset[str]:
    """Hook events that can end a turn for this session.

    A hook that names only its harness family (Cursor hooks carry
    ``YOKE_EXECUTOR=cursor``, not the surface) gets every event any of that
    family's surfaces declares, so a surface that never fires ``Stop`` is
    not missed for want of a surface label.
    """
    events = {"Stop"}
    events.update(
        capability.turn_end_event
        for capability in _capabilities_for_context(executor, surface)
    )
    return frozenset(events)


def liveness_process_names(executor: str | None) -> tuple[str, ...]:
    """Process basenames a surface permits as liveness-only anchors."""
    names = {
        name
        for capability in _capabilities_for_executor(executor)
        for name in capability.liveness_process_names
    }
    return tuple(sorted(names))


def capabilities_for_harness(harness_id: str) -> dict[str, dict[str, object]]:
    """Return serialized facts for one canonical harness family."""
    prefix = "claude-" if harness_id == "claude-code" else f"{harness_id}-"
    return {
        surface: capability.to_json()
        for surface, capability in SESSION_SURFACE_CAPABILITIES.items()
        if surface.startswith(prefix)
    }


__all__ = [
    "SESSION_SURFACE_CAPABILITIES",
    "SessionSurfaceCapability",
    "WakeAuthority",
    "capabilities_for_harness",
    "capability_for_surface",
    "liveness_process_names",
    "native_wake_supported",
    "operator_wake_instruction",
    "native_create_timeout_seconds",
    "stop_denial_continuation_supported",
    "surface_wake_authority",
    "turn_end_events",
]
