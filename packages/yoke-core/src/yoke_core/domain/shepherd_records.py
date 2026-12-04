"""Record formatting helpers for shepherd commands."""

from __future__ import annotations

from datetime import datetime
from yoke_contracts.timestamps import utc_now, format_instant


def now_iso() -> datetime:
    return utc_now()


def format_row(row) -> str:
    return "|".join(
        ""
        if value is None
        else format_instant(value)
        if isinstance(value, datetime)
        else str(value)
        for value in tuple(row)
    )
