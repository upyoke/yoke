"""Wait for the local-core containers to be usable before reporting start.

Each wait polls one Docker-visible fact on a fixed budget. A container that
stops while being waited on fails at once with its own name; a budget that
runs out names the last observation. Either way the database volume is kept
and the recovery is ``yoke core logs`` then ``yoke core start`` again.
"""

from __future__ import annotations

from typing import Callable

from yoke_cli.local_core import docker_plan as dp
from yoke_cli.local_core import runtime as lc_runtime
from yoke_cli.local_core.runner import CommandResult, CommandRunner

Sleep = Callable[[float], None]

#: Readiness budgets: attempts x interval seconds.
POSTGRES_READY_ATTEMPTS = 60
API_READY_ATTEMPTS = 180
READY_INTERVAL_SECONDS = 1.0

_RECOVERY = (
    "Inspect `yoke core logs`, then rerun `yoke core start`; "
    "the database volume is kept."
)


def wait_for_postgres(
    runner: CommandRunner,
    *,
    sleep: Sleep,
    attempts: int = POSTGRES_READY_ATTEMPTS,
    interval: float = READY_INTERVAL_SECONDS,
) -> tuple[CommandResult, dp.Issue | None]:
    """Wait until the owned Postgres container accepts TCP connections."""
    probe = dp.postgres_ready_cmd()
    result = runner.run(probe, timeout=15)
    for attempt in range(1, attempts + 1):
        if result.returncode == 0:
            return result, None
        text = (result.stderr or result.stdout).strip()
        lowered = text.lower()
        if "no such container" in lowered or "is not running" in lowered:
            return result, dp.issue(
                "postgres_container_exited",
                f"{dp.DB_CONTAINER} stopped before accepting connections: "
                f"{text[-300:]}",
                _RECOVERY,
            )
        if attempt == attempts:
            break
        sleep(interval)
        result = runner.run(probe, timeout=15)
    text = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
    return result, dp.issue(
        "postgres_not_ready",
        f"{dp.DB_CONTAINER} did not accept connections within "
        f"{int(attempts * interval)}s; last probe: {text[-300:]}",
        _RECOVERY,
    )


def wait_for_api(
    runner: CommandRunner,
    *,
    sleep: Sleep,
    attempts: int = API_READY_ATTEMPTS,
    interval: float = READY_INTERVAL_SECONDS,
) -> dp.Issue | None:
    """Wait until the API container runs and its health check passes."""
    status = lc_runtime.container_status(runner, dp.API_CONTAINER)
    for attempt in range(1, attempts + 1):
        if not status["running"]:
            return dp.issue(
                "api_container_exited",
                f"{dp.API_CONTAINER} stopped during startup "
                f"(health {status['health']})",
                _RECOVERY,
            )
        if status["health"] in {"healthy", "unknown"}:
            return None
        if attempt == attempts:
            break
        sleep(interval)
        status = lc_runtime.container_status(runner, dp.API_CONTAINER)
    return dp.issue(
        "api_not_healthy",
        f"{dp.API_CONTAINER} was not healthy within {int(attempts * interval)}s "
        f"(last health {status['health']})",
        _RECOVERY,
    )


__all__ = [
    "API_READY_ATTEMPTS",
    "POSTGRES_READY_ATTEMPTS",
    "READY_INTERVAL_SECONDS",
    "wait_for_api",
    "wait_for_postgres",
]
