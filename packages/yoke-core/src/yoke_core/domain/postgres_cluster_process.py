"""Resolve and run Postgres executables detached from the calling terminal."""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from yoke_contracts import terminal_detached_process
from yoke_contracts.windows_preflight import launch_denial

_WINDOWS = os.name == "nt"
#: Win32 CREATE_NO_WINDOW; named here so non-Windows tests can see it.
CREATE_NO_WINDOW = 0x08000000

#: Windows loader status STATUS_DLL_NOT_FOUND.
LOADER_STATUS = 0xC0000135
LOADER_HINT = (
    "embedded_postgres_load_failed: Windows loader status 0xC0000135 "
    "means a PostgreSQL runtime DLL is missing or inaccessible. Yoke installs "
    "the Microsoft Visual C++ runtime (vcruntime140.dll, vcruntime140_1.dll, "
    "msvcp140.dll) into the engine bin directory before each start; retry "
    "`yoke local-postgres start` to repair it. If it still fails, check owner "
    "access to the engine bin directory and bundled DLLs and repair the "
    "downloaded engine installation."
)
#: A start helper whose session job forbids breakaway would leave a server
#: that dies when the invoking command's session closes.
BREAKAWAY_DENIED = (
    "postgres_job_breakaway_denied: Windows refused to start pg_ctl outside "
    "this command's job, so the server would stop when the "
    "command's session closes. Run `yoke local-postgres start` from an "
    "interactive terminal on this machine, or from a remote shell whose job "
    "allows breakaway, before the command that needs the database."
)


def executable(bin_dir: Optional[Path], name: str) -> str:
    """Resolve one Postgres executable from an optional pinned bin dir.

    ``None`` falls back to ``PATH`` (bare name); a directory pins the
    tool. One resolution rule shared by the cluster lifecycle (via
    :func:`yoke_core.domain.postgres_cluster.binary`) and standalone tool
    invocations such as the universe-export ``pg_dump``.
    """
    if _WINDOWS:
        name += ".exe"
    if bin_dir is None:
        return name
    return str(bin_dir / name)


def _env() -> dict:
    # LC_ALL=C avoids the macOS "postmaster became multithreaded during
    # startup" FATAL that fires when the cluster inherits an unset/invalid
    # locale.
    return {**os.environ, "LC_ALL": "C", "LANG": "C"}


def _run(
    argv, *, env: dict | None = None, server: bool = False, **kw,
) -> subprocess.CompletedProcess:
    # initdb, pg_ctl and psql run while setup's wizard may own the terminal;
    # detached, they can neither read it nor take its foreground, and the
    # server pg_ctl starts is not tied to the terminal's session.
    # ``server`` marks the pg_ctl start whose postmaster must outlive the
    # caller. Windows OpenSSH runs each command in a job it terminates when the
    # session closes, and the postmaster inherits pg_ctl's job and console. So
    # on Windows pg_ctl starts only where no known job close kills it, with its own
    # hidden console: every backend the postmaster later starts attaches to
    # that console, and one left on the closed SSH console dies with
    # 0xC0000142 and takes the server down.
    run = terminal_detached_process.run
    survives_job = server and _WINDOWS
    if survives_job:
        from yoke_contracts.platform_process_windows import (
            JOB_INSPECTION_FAILED, run_surviving_job_close,
        )

        run = run_surviving_job_close
        kw.update(creationflags=CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
    selected_env = dict(env if env is not None else _env())
    if _WINDOWS:
        bin_dir = Path(argv[0]).parent
        selected_env["PATH"] = os.pathsep.join([
            str(bin_dir), str(bin_dir / "DLLs"),
            selected_env.get("PATH", ""),
        ])
    # A postmaster must never keep a captured pipe open after pg_ctl exits.
    # Real files bound the wait to the helper, even when grandchildren inherit.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as out, \
            tempfile.TemporaryFile(mode="w+", encoding="utf-8") as err:
        try:
            result = run(
                argv, env=selected_env, text=True, stdout=out, stderr=err,
                timeout=kw.pop("timeout", 90), **kw,
            )
        except OSError as exc:
            # A launch application control denies is a named refusal, not a traceback.
            if (denied := launch_denial(exc, str(argv[0]))) is not None:
                return subprocess.CompletedProcess(argv, 1, "", denied)
            if survives_job and getattr(exc, "winerror", None) == 5:
                return subprocess.CompletedProcess(argv, 1, "", BREAKAWAY_DENIED)
            if survives_job and str(exc).startswith(JOB_INSPECTION_FAILED):
                return subprocess.CompletedProcess(argv, 1, "", str(exc))
            raise
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(
                argv, 1, "", "postgres_process_timeout: helper did not exit within "
                "its deadline; inspect server.log and retry the local Postgres command.",
            )
        out.seek(0)
        err.seek(0)
        result.stdout, result.stderr = out.read(), err.read()
    if result.returncode == LOADER_STATUS:
        result.stderr += LOADER_HINT
    return result


@dataclass(frozen=True)
class StartFailure:
    """Which tool stopped a cluster start, and with what exit status."""

    tool: str
    returncode: int
    output: str = ""

    def describe(self, log_file: Path) -> str:
        """Name ``server.log`` only when the server got far enough to write it."""
        status = f"{self.tool} exited 0x{self.returncode & 0xFFFFFFFF:08X}"
        detail = f"; see {log_file}" if log_file.is_file() else ""
        output = self.output.strip()
        if self.returncode == LOADER_STATUS and LOADER_HINT not in output:
            output = f"{output} {LOADER_HINT}".strip()
        message = f"embedded Postgres failed to start: {status}{detail}."
        return f"{message} {output}" if output else message
