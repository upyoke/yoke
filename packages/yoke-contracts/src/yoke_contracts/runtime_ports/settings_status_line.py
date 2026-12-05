"""Runtime interface for one Yoke region of ``.claude/settings.local.json``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, cast

from yoke_contracts.runtime_ports.loader import load_port


class SettingsStatusLine(Protocol):
    """Operations and values supplied by the executing adapter."""

    STATUS_LINE_MANIFEST_KEY: str
    apply_settings_status_line: Callable[..., Any]


def get_settings_status_line() -> SettingsStatusLine:
    return cast(SettingsStatusLine, load_port("settings_status_line", SettingsStatusLine))
