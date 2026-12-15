"""Register this machine in the local universe that ``yoke init --local`` owns.

The relay polls the local universe as its operating actor, and its first poll
asks that universe's machine registry for this machine. Init therefore
registers here, on ``connections.local`` whatever connection is active, after
the operating actor is bound. The call never leaves this machine and changes
no other connection; a local-postgres connection stores no bearer.

Registration is idempotent, so rerunning init repairs a machine an earlier
release left out of the registry. A refusal fails init with its reason.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

from yoke_cli.config.local_universe_connection import (
    LOCAL_ENV,
    LocalUniverseSetupError,
)
from yoke_cli.config.machine_registration import register_this_machine


def register_local_machine(config_path: Optional[str]) -> dict[str, Any]:
    """Register this machine on ``local``; refuse init when the registry refuses."""
    outcome = register_this_machine(config_path, environment=LOCAL_ENV)
    if outcome.get("registered"):
        return outcome
    reason = str(outcome.get("reason") or "the local registry refused this machine")
    raise LocalUniverseSetupError(
        f"local_machine_registration_failed: {reason}; the relay cannot poll an "
        "unregistered machine. Fix the cause named above, then rerun "
        "`yoke init --local`, which registers this machine again"
    )


def summary_line(report: Mapping[str, Any]) -> str:
    """The init summary's registry line."""
    machine = (report.get("machine_registry") or {}).get("machine_id")
    return f"machine registry: {machine} registered on {LOCAL_ENV}"


__all__ = ["register_local_machine", "summary_line"]
