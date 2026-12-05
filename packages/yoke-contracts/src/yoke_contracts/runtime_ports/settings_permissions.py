"""Runtime interface for one Yoke region of ``.claude/settings.local.json``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, cast

from yoke_contracts.runtime_ports.loader import load_port


class SettingsPermissions(Protocol):
    """Operations and values supplied by the executing adapter."""

    apply_settings_permissions: Callable[..., Any]


def get_settings_permissions() -> SettingsPermissions:
    return cast(SettingsPermissions, load_port("settings_permissions", SettingsPermissions))
