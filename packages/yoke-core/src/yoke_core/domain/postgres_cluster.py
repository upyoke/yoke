"""Shared initdb/pg_ctl choreography for Yoke-managed Postgres clusters.

One cluster-lifecycle core, two frontends:

* :mod:`yoke_core.tools.pg_testcluster` — the disposable test cluster
  (installed embedded binaries or PATH, scratch root, durability turned off).
* :mod:`yoke_core.domain.local_universe` — the embedded local-mode engine
  (machine-runtime binaries, durable data under ``~/.yoke/``).

Both frontends describe their cluster with a :class:`ClusterSpec` and call
the same functions here, so the initdb/pg_ctl mechanics never fork. Every
managed cluster is unix-socket-only (``listen_addresses=''``) with trust
auth on the socket. The socket directory is private to the current user; it
normally lives inside the cluster root, but may use a short external path on
platforms with restrictive Unix-socket path limits. No TCP port is ever
claimed.
"""

from __future__ import annotations

from yoke_contracts.machine_config.directories import (
    create_private_directory,
    shortest_temp_directory,
)

import hashlib
import os
import re
import shlex
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from yoke_core.domain.postgres_cluster_process import StartFailure, _env, _run, executable
from yoke_contracts.owner_private_path import create_owner_private_directory
from yoke_contracts.platform_fs import remove_tree

_WINDOWS = os.name == "nt"

#: The in-socket-directory port suffix Postgres uses to name the socket
#: file (``.s.PGSQL.<port>``). With ``listen_addresses=''`` no TCP socket
#: is bound, so this never collides with another server: each managed
#: cluster owns a private socket directory.
SOCKET_PORT = 5432

# sun_path is 104 bytes on macOS/BSD and 108 on Linux, including the trailing NUL.
_MAX_POSTGRES_SOCKET_PATH_BYTES = 107 if sys.platform.startswith("linux") else 103


class PostgresClusterError(RuntimeError):
    """A managed cluster's filesystem boundary is unsafe or unavailable."""


@dataclass(frozen=True)
class ClusterSpec:
    """Everything the lifecycle core needs to manage one cluster.

    ``bin_dir=None`` resolves ``initdb``/``pg_ctl``/``psql``/``pg_isready``
    from ``PATH``; a concrete directory pins them (embedded binaries).
    ``server_settings`` render as ``-c name=value`` server options.
    ``stop_mode`` is ``fast`` for durable clusters (checkpoint on stop)
    and ``immediate`` for throwaway ones.
    """

    root: Path
    superuser: str
    server_settings: Tuple[Tuple[str, str], ...] = ()
    bin_dir: Optional[Path] = None
    stop_mode: str = "fast"
    socket_dir: Optional[Path] = None

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def sock_dir(self) -> Path:
        return self.socket_dir if self.socket_dir is not None else self.root / "sock"

    @property
    def socket_host(self) -> str:
        return self.sock_dir.as_posix() if _WINDOWS else str(self.sock_dir)

    @property
    def log_file(self) -> Path:
        return self.root / "server.log"


def socket_dir_for_root(root: Path) -> Optional[Path]:
    """Return a stable short socket directory only when ``root / sock`` is too long."""
    socket_name = f".s.PGSQL.{SOCKET_PORT}"
    if len(os.fsencode(root / "sock" / socket_name)) <= _MAX_POSTGRES_SOCKET_PATH_BYTES:
        return None
    uid = getattr(os, "getuid", lambda: 0)()
    digest = hashlib.sha256(os.fsencode(root.absolute())).hexdigest()[:12]
    base = shortest_temp_directory()
    if base is None:
        raise PostgresClusterError(
            "no writable temporary directory is available for a Postgres Unix "
            f"socket (cluster root {root}). Create a writable temp directory and retry."
        )
    fallback = base / f"yoke-pg-{uid}-{digest}"
    if len(os.fsencode(fallback / socket_name)) > _MAX_POSTGRES_SOCKET_PATH_BYTES:
        raise PostgresClusterError(
            "cluster root and temp directory are too long for a Postgres Unix "
            f"socket (cluster root {root}). Choose a shorter cluster root and retry."
        )
    return fallback


def binary(spec: ClusterSpec, name: str) -> str:
    """Resolve one Postgres executable per the spec's binary source."""
    return executable(spec.bin_dir, name)


def dsn(spec: ClusterSpec, dbname: str = "postgres") -> str:
    """Key/value DSN for the cluster over its unix socket."""
    from psycopg.conninfo import make_conninfo
    return make_conninfo(host=spec.socket_host, user=spec.superuser, dbname=dbname)


def psql(
    spec: ClusterSpec,
    sql: str,
    dbname: str = "postgres",
    *,
    statement_timeout_ms: int | None = None,
) -> subprocess.CompletedProcess:
    """Run *sql* through ``psql``, optionally bounding how long it may block.

    ``statement_timeout_ms`` travels as a connection option rather than a
    leading ``SET``: ``psql -c`` wraps a multi-statement string in one
    transaction, and ``DROP DATABASE`` cannot run inside a transaction block.
    A bounded statement fails loudly instead of parking on a lock forever.
    """
    env = _env()
    if statement_timeout_ms is not None:
        env["PGOPTIONS"] = f"-c statement_timeout={statement_timeout_ms}"
    return _run(
        [binary(spec, "psql"), "-h", spec.socket_host, "-U", spec.superuser,
         "-d", dbname, "-Atc", sql],
        env=env,
    )


def is_running(spec: ClusterSpec) -> bool:
    """Whether the cluster's postmaster is alive, ready to accept connections or not."""
    if not spec.data_dir.exists():
        return False
    return _run([binary(spec, "pg_ctl"), "-D", str(spec.data_dir), "status"]).returncode == 0


def is_ready(spec: ClusterSpec) -> bool:
    if not spec.data_dir.exists():
        return False
    res = _run(
        [
            binary(spec, "pg_isready"),
            "-h",
            spec.socket_host,
            "-U",
            spec.superuser,
        ]
    )
    return res.returncode == 0


def log_tail(spec: ClusterSpec, max_lines: int = 80) -> str:
    if not spec.log_file.exists():
        return ""
    lines = spec.log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-max_lines:]) + "\n"


def initdb_if_needed(spec: ClusterSpec) -> StartFailure | None:
    """Initialize the data directory once; recover a partial init."""
    data_dir = spec.data_dir
    if (data_dir / "PG_VERSION").exists():
        return None
    if data_dir.exists():
        remove_tree(data_dir)
    res = _run(
        [
            binary(spec, "initdb"),
            "-D",
            str(data_dir),
            "-U",
            spec.superuser,
            "--auth=trust",
            "--locale=C",
            "--encoding=UTF8",
        ]
    )
    if res.returncode != 0:
        return StartFailure("initdb", res.returncode, res.stdout + res.stderr)
    return None


def data_dir_major_mismatch(spec: ClusterSpec) -> Optional[str]:
    """Name an initialized data directory the spec's server cannot open.

    Returns ``"data directory PG N, server PG M"`` when the major versions
    differ, else ``None`` (uninitialized, unreadable, or matching).
    """
    marker = spec.data_dir / "PG_VERSION"
    if not marker.is_file():
        return None
    data_major = marker.read_text(encoding="utf-8", errors="replace").strip()
    try:
        res = _run([binary(spec, "pg_ctl"), "--version"])
    except FileNotFoundError:
        return None
    version = re.search(r"\(PostgreSQL\)\s+(\d+)", res.stdout or "")
    server_major = version.group(1) if res.returncode == 0 and version else ""
    if not server_major or server_major == data_major:
        return None
    return f"data directory PG {data_major}, server PG {server_major}"


def server_options(spec: ClusterSpec) -> str:
    """The ``pg_ctl -o`` option string: socket-only plus spec settings."""
    parts = [
        "-k " + (subprocess.list2cmdline([spec.sock_dir.as_posix()])
                  if _WINDOWS else shlex.quote(str(spec.sock_dir))),
        f"-p {SOCKET_PORT}",
        "-c listen_addresses=" if _WINDOWS else "-c listen_addresses=''",
    ]
    parts.extend(f"-c {name}={value}" for name, value in spec.server_settings)
    return " ".join(parts)


def start_server(spec: ClusterSpec, *, timeout_s: Optional[int] = None) -> subprocess.CompletedProcess:
    wait_options = ["-t", str(timeout_s)] if timeout_s is not None else []
    return _run(
        [
            binary(spec, "pg_ctl"),
            "-D",
            str(spec.data_dir),
            "-l",
            str(spec.log_file),
            "-o",
            server_options(spec),
            *wait_options,
            "-w",
            "start",
        ],
        # Start at the cluster root so the Windows pg_ctl wrapper cannot pin a lane.
        cwd=str(spec.root), server=True,
        timeout=timeout_s if timeout_s is not None else 90,
    )


def ensure_started(spec: ClusterSpec) -> int:
    """Idempotently bring the cluster up; return the failing exit code or 0."""
    failure = start_failure(spec)
    if failure is None:
        return 0
    print(failure.describe(spec.log_file), file=sys.stderr)
    if failure.tool == "pg_ctl":
        sys.stderr.write(log_tail(spec))
    return failure.returncode


def start_failure(spec: ClusterSpec, *, timeout_s: Optional[int] = None) -> Optional[StartFailure]:
    """Initdb if new and start if down; name the tool that failed, if any."""
    create_private_directory(spec.root.parent)
    if _WINDOWS:
        create_owner_private_directory(spec.root)
    else:
        create_private_directory(spec.root)
    _ensure_private_socket_dir(spec.sock_dir)
    if failure := initdb_if_needed(spec):
        return failure
    if not is_ready(spec):
        res = start_server(spec) if timeout_s is None else start_server(spec, timeout_s=timeout_s)
        if res.returncode != 0:
            return StartFailure("pg_ctl", res.returncode, res.stdout + res.stderr)
    return None


def _ensure_private_socket_dir(path: Path) -> None:
    """Create and validate the trust-auth socket directory without symlinks."""
    try:
        if _WINDOWS:
            create_private_directory(path.parent)
            create_owner_private_directory(path)
            return
        create_private_directory(path)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            getuid = getattr(os, "getuid")
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != getuid():
                raise OSError("socket path must be a directory owned by this user")
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    except OSError as exc:
        raise PostgresClusterError(
            f"Postgres socket path is not a private directory: {path}: {exc}. "
            "choose an owner-only directory and retry local Postgres startup."
        ) from exc


def stop(spec: ClusterSpec) -> int:
    """Stop the server (keep the data directory). No-op when absent/down."""
    if not spec.data_dir.exists():
        return 0
    res = _run([binary(spec, "pg_ctl"), "-D", str(spec.data_dir), "-m", spec.stop_mode, "stop"])
    # A server that stopped answering is not stopped: only a postmaster that
    # has exited counts, or its processes outlive a stop reported as done.
    return 0 if res.returncode == 0 or not is_running(spec) else res.returncode


def destroy(spec: ClusterSpec) -> int:
    """Stop the server and remove the whole cluster root."""
    rc = stop(spec)
    if rc != 0:
        return rc
    if spec.root.exists():
        remove_tree(spec.root)
    if spec.socket_dir is not None:
        try:
            spec.socket_dir.rmdir()
        except OSError:
            pass
    return 0


__all__ = [
    "ClusterSpec", "PostgresClusterError", "SOCKET_PORT", "binary",
    "data_dir_major_mismatch", "destroy", "dsn", "ensure_started", "executable",
    "initdb_if_needed", "is_ready", "is_running", "log_tail", "psql", "server_options",
    "start_failure",
    "socket_dir_for_root", "start_server", "stop",
]
