"""Keep this machine's hook resident warm from the standing relay.

A resident retires after ``RESIDENT_IDLE_TIMEOUT_SECONDS`` without a hook. A
session's first hooks then pay its cold start inside their own budget. On
native Windows, Cursor fires sessionStart and the first prompt together,
under the load of an opening agent chat. That cold start outran the 10 s
budget, and the first prompt lost its startup orientation.

The relay already runs for the whole login on every machine it serves. Once
per refresh interval, well inside the idle window, its maintenance tick:

* does nothing off native Windows. Keeping a resident costs about 80 MB of
  private memory for as long as the login lasts; macOS, Linux and WSL keep
  idle retirement, where no first-turn miss was measured;
* does nothing on a machine with no registered project checkout;
* does nothing unless the relay's own build is the one hooks run (the
  installed ``yoke`` launcher at its tool location). A relay pinned to another release, or a source build,
  would otherwise start a resident of its own build each cycle, which the
  first hook then restarts cold;
* sends a health probe to a resident of this build, which counts as
  activity and keeps it from retiring;
* starts one when none listens, through the same start lock, pipe or
  socket and machine home the hook client uses, so there is never a second
  resident for that scope;
* leaves a resident of any other build alone. It is not pinged, so it
  retires at idle. The hook client already answers a build mismatch with a
  restart, so an old-build resident is never kept alive past an upgrade.

Hooks never depend on this. With no relay running, the first hook of a
session starts the resident itself, as it always has; only slower.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Callable

from yoke_contracts.hook_evaluator_protocol import RESIDENT_IDLE_TIMEOUT_SECONDS

# Four refreshes per idle window: one missed tick (a slow poll, a sleep) still
# leaves the resident well inside its window.
REFRESH_INTERVAL_SECONDS = RESIDENT_IDLE_TIMEOUT_SECONDS / 4

WARM = "warm"
STARTED = "started"
OTHER_BUILD = "other_build"
NO_PROJECT = "no_project"
UNSUPPORTED = "unsupported"
OFF_PLATFORM = "off_platform"
BUILD_SKEW = "build_skew"

# A version probe that cannot answer quickly counts as a build mismatch: the
# relay's loop must not stall behind a CLI start on a loaded machine.
_VERSION_PROBE_SECONDS = 5
# One answered probe per (launcher path, launcher mtime, relay version).
_VERSION_CACHE: dict[tuple[str, int, str], str] = {}


def _platform_keeps_warm() -> bool:
    """Native Windows only: where the cold first turn was measured."""
    return os.name == "nt"


def _installed_hook_cli_version(relay_version: str) -> str:
    """The version the installed ``yoke`` launcher reports, or ``""``.

    The launcher is the installed operator CLI at its fixed tool location,
    found the way the relay's release follow finds it: the relay's own PATH
    can be a stale logon PATH that does not list it. It is probed with the
    relay's own Python state stripped, or it would report the relay's
    release as its own.

    The answer is cached for the launcher path, its modification time and
    this relay's own version, so the relay starts ``yoke --version`` again
    only after an install, an update or its own restart onto another build.
    A probe that fails or times out is not cached.
    """
    from yoke_cli.config.cli_release_runtime import operator_launcher_path
    from yoke_contracts.machine_config.relay_instance import (
        strip_relay_owned_python_state,
    )
    from yoke_contracts.shell_path_state import tool_bin_dir

    launcher = str(operator_launcher_path(Path(tool_bin_dir())))
    try:
        key = (launcher, os.stat(launcher).st_mtime_ns, relay_version)
    except OSError:
        return ""
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    try:
        result = subprocess.run(
            [launcher, "--version"],
            capture_output=True,
            text=True,
            timeout=_VERSION_PROBE_SECONDS,
            stdin=subprocess.DEVNULL,
            env=strip_relay_owned_python_state(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = result.stdout.strip().splitlines() if result.returncode == 0 else []
    version = lines[-1].strip() if lines else ""
    if version:
        _VERSION_CACHE.clear()  # Only the current key is ever useful.
        _VERSION_CACHE[key] = version
    return version


def keep_resident_warm() -> str:
    """Probe or start this build's resident; return what it found."""
    from yoke_cli.hook_resident_client import _request
    from yoke_cli.hook_resident_start import _start_resident
    from yoke_contracts import hook_resident_paths
    from yoke_contracts.hook_resident_health import resident_revision_problem
    from yoke_contracts.machine_config import reader as machine_config

    from yoke_contracts.engine_version import installed_engine_version

    if not _platform_keeps_warm():
        return OFF_PLATFORM
    if not machine_config.all_registered_checkouts(existing_only=True):
        return NO_PROJECT
    relay_version = installed_engine_version()
    if not relay_version or _installed_hook_cli_version(relay_version) != relay_version:
        return BUILD_SKEW
    paths = hook_resident_paths.resident_paths()
    if hook_resident_paths.resident_transport_refusal(paths) is not None:
        return UNSUPPORTED
    request = _request("SessionStart", "{}", True, "")
    problem = resident_revision_problem(paths.socket, request.revision)
    if not problem:
        return WARM
    if not problem.startswith("YOKE_HOOK_RESIDENT_UNREACHABLE"):
        return OTHER_BUILD
    # The start lock admits one launcher; a hook starting it at the same
    # moment wins or loses that lock, and either way one resident listens.
    _start_resident(paths, request.environment)
    return STARTED


class ResidentKeepWarm:
    """A relay maintenance step that refreshes at most once per interval."""

    def __init__(
        self,
        *,
        refresh: Callable[[], str] = keep_resident_warm,
        clock: Callable[[], float] = time.monotonic,
        interval_seconds: float = REFRESH_INTERVAL_SECONDS,
    ) -> None:
        self._refresh = refresh
        self._clock = clock
        self._interval = interval_seconds
        self._next_at = 0.0
        self.last_outcome = ""

    def __call__(self) -> None:
        now = self._clock()
        if now < self._next_at:
            return
        self._next_at = now + self._interval
        try:
            self.last_outcome = self._refresh()
        except Exception as exc:  # noqa: BLE001 — a hook can still start it
            self.last_outcome = f"failed:{type(exc).__name__}"
            import sys

            print(
                f"hook resident keep-warm failed ({type(exc).__name__}: {exc}); "
                "the next session hook starts the resident itself; "
                "check: yoke watch doctor -- --only hook-resident",
                file=sys.stderr,
                flush=True,
            )


def with_resident_keep_warm(maintenance: Callable[[], None]) -> Callable[[], None]:
    """Run the relay's own *maintenance*, then this machine's keep-warm step."""
    keep_warm = ResidentKeepWarm()

    def maintain() -> None:
        maintenance()
        keep_warm()

    return maintain


__all__ = [
    "REFRESH_INTERVAL_SECONDS",
    "ResidentKeepWarm",
    "keep_resident_warm",
    "with_resident_keep_warm",
]
