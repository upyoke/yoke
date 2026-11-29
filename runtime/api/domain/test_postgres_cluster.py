"""Tests for the shared Postgres cluster-lifecycle core."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from yoke_contracts.machine_config.directories import shortest_temp_directory
from yoke_contracts.owner_private_path import is_owner_private_directory
from yoke_core.domain import postgres_cluster
from yoke_core.domain.postgres_cluster import ClusterSpec

EXE = ".exe" if os.name == "nt" else ""


def _completed(stdout: str = "", returncode: int = 0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


def _spec(tmp_path: Path, **overrides) -> ClusterSpec:
    defaults = dict(root=tmp_path / "cluster", superuser="clusteruser")
    defaults.update(overrides)
    return ClusterSpec(**defaults)


def test_binary_resolution_path_vs_pinned_dir(tmp_path):
    from_path = _spec(tmp_path)
    pinned = _spec(tmp_path, bin_dir=tmp_path / "engine" / "bin")

    assert postgres_cluster.binary(from_path, "initdb") == f"initdb{EXE}"
    assert postgres_cluster.binary(pinned, "initdb") == str(
        tmp_path / "engine" / "bin" / f"initdb{EXE}"
    )


def test_socket_path_at_platform_limit_stays_with_cluster_root():
    socket_name = f".s.PGSQL.{postgres_cluster.SOCKET_PORT}"
    suffix_size = len(os.fsencode(f"/sock/{socket_name}"))
    root_size = postgres_cluster._MAX_POSTGRES_SOCKET_PATH_BYTES - suffix_size
    root = Path("/" + ("r" * (root_size - 1)))

    assert len(os.fsencode(root / "sock" / socket_name)) == (
        postgres_cluster._MAX_POSTGRES_SOCKET_PATH_BYTES
    )
    assert postgres_cluster.socket_dir_for_root(root) is None
    assert postgres_cluster.socket_dir_for_root(Path(f"{root}x")) is not None


def test_socket_fallback_skips_unwritable_shorter_root(monkeypatch, tmp_path):
    long_root = tmp_path / ("nested-machine-home-" * 8) / "local-universe"
    with tempfile.TemporaryDirectory(
        prefix="yoke-fallback-test-", dir=shortest_temp_directory()
    ) as short_temp:
        preferred = Path(short_temp)
        monkeypatch.setattr(tempfile, "gettempdir", lambda: str(preferred))
        original_access = os.access

        def access(path, mode):
            if Path(path) == Path("/tmp"):
                return False
            return original_access(path, mode)

        monkeypatch.setattr(os, "access", access)
        assert postgres_cluster.socket_dir_for_root(long_root).parent == preferred


def test_dsn_targets_unix_socket_with_superuser(tmp_path):
    spec = _spec(tmp_path)
    assert postgres_cluster.dsn(spec) == (
        f"host={spec.socket_host} user=clusteruser dbname=postgres"
    )
    assert postgres_cluster.dsn(spec, dbname="other").endswith("dbname=other")


def test_psql_carries_statement_timeout_as_a_connection_option(monkeypatch, tmp_path):
    """A bounded statement must not ride in the SQL string.

    ``psql -c`` wraps a multi-statement string in one transaction, and
    ``DROP DATABASE`` cannot run inside a transaction block — so a leading
    ``SET statement_timeout`` would break the very statements that most need
    the bound. PGOPTIONS applies it at connect time instead.
    """
    spec = _spec(tmp_path)
    seen = {}

    def fake_run(argv, **kw):
        seen["argv"] = argv
        seen["env"] = kw.get("env")
        return _completed()

    monkeypatch.setattr(postgres_cluster, "_run", fake_run)

    postgres_cluster.psql(spec, "DROP DATABASE x", statement_timeout_ms=5000)

    assert seen["env"]["PGOPTIONS"] == "-c statement_timeout=5000"
    assert "DROP DATABASE x" in seen["argv"]


def test_psql_without_a_timeout_sets_no_connection_option(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    monkeypatch.delenv("PGOPTIONS", raising=False)
    seen = {}

    def fake_run(argv, **kw):
        seen["env"] = kw.get("env")
        return _completed()

    monkeypatch.setattr(postgres_cluster, "_run", fake_run)

    postgres_cluster.psql(spec, "SELECT 1")

    assert "PGOPTIONS" not in (seen["env"] or {})


def test_initdb_recovers_partial_nonempty_data_dir(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    partial_data = spec.data_dir
    partial_data.mkdir(parents=True)
    (partial_data / "leftover").write_text("partial init", encoding="utf-8")
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        assert not (partial_data / "leftover").exists()
        return _completed()

    monkeypatch.setattr(postgres_cluster, "_run", fake_run)

    assert postgres_cluster.initdb_if_needed(spec) is None
    assert calls == [
        [
            f"initdb{EXE}",
            "-D",
            str(partial_data),
            "-U",
            "clusteruser",
            "--auth=trust",
            "--locale=C",
            "--encoding=UTF8",
        ]
    ]


def test_initdb_noop_when_cluster_exists(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    spec.data_dir.mkdir(parents=True)
    (spec.data_dir / "PG_VERSION").write_text("17\n", encoding="utf-8")
    monkeypatch.setattr(
        postgres_cluster,
        "_run",
        lambda argv, **kw: pytest.fail("initdb must not run on a live data dir"),
    )

    assert postgres_cluster.initdb_if_needed(spec) is None


def test_server_options_render_socket_only_plus_settings(tmp_path):
    spec = _spec(
        tmp_path,
        server_settings=(("max_connections", "50"), ("fsync", "off")),
    )
    opts = postgres_cluster.server_options(spec)

    # pg_ctl hands -o to cmd.exe on Windows, where '' would reach Postgres verbatim.
    no_listen = "-c listen_addresses=" + ("" if os.name == "nt" else "''")
    assert opts == (
        f"-k {spec.socket_host} -p {postgres_cluster.SOCKET_PORT} {no_listen}"
        " -c max_connections=50 -c fsync=off"
    )


def test_start_server_uses_pinned_binaries_and_options(monkeypatch, tmp_path):
    spec = _spec(tmp_path, bin_dir=tmp_path / "engine" / "bin")
    calls = []
    monkeypatch.setattr(
        postgres_cluster,
        "_run",
        lambda argv, **kw: calls.append(argv) or _completed(),
    )

    assert postgres_cluster.start_server(spec).returncode == 0
    argv = calls[0]
    assert argv[0] == str(tmp_path / "engine" / "bin" / f"pg_ctl{EXE}")
    assert argv[argv.index("-o") + 1] == postgres_cluster.server_options(spec)
    assert argv[-2:] == ["-w", "start"]


def test_stop_uses_spec_stop_mode(monkeypatch, tmp_path):
    spec = _spec(tmp_path, stop_mode="immediate")
    spec.data_dir.mkdir(parents=True)
    calls = []
    monkeypatch.setattr(
        postgres_cluster,
        "_run",
        lambda argv, **kw: calls.append(argv) or _completed(),
    )

    assert postgres_cluster.stop(spec) == 0
    assert calls[0][calls[0].index("-m") + 1] == "immediate"


@pytest.mark.parametrize(("stop_rc", "alive", "expected"), [(0, True, 0), (1, False, 0), (1, True, 1)])
def test_stop_succeeds_only_once_the_postmaster_exits(monkeypatch, tmp_path, stop_rc, alive, expected):
    spec = _spec(tmp_path)
    spec.data_dir.mkdir(parents=True)
    monkeypatch.setattr(postgres_cluster, "_run", lambda argv, **kw: _completed(returncode=stop_rc))
    # A live postmaster that no longer answers must not count as stopped.
    monkeypatch.setattr(postgres_cluster, "is_ready", lambda s: False)
    monkeypatch.setattr(postgres_cluster, "is_running", lambda s: alive)
    assert postgres_cluster.stop(spec) == expected


def test_running_is_pg_ctl_status(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    assert not postgres_cluster.is_running(spec)
    spec.data_dir.mkdir(parents=True)
    calls = []
    monkeypatch.setattr(postgres_cluster, "_run", lambda argv, **kw: calls.append(argv) or _completed(returncode=3))
    assert not postgres_cluster.is_running(spec)
    assert calls[0][-1] == "status" and calls[0][calls[0].index("-D") + 1] == str(spec.data_dir)


def test_ensure_started_skips_start_when_ready(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    calls = []
    monkeypatch.setattr(
        postgres_cluster,
        "initdb_if_needed",
        lambda s: calls.append("initdb"),
    )
    monkeypatch.setattr(postgres_cluster, "is_ready", lambda s: True)
    monkeypatch.setattr(
        postgres_cluster,
        "start_server",
        lambda s: pytest.fail("must not start an already-ready cluster"),
    )

    assert postgres_cluster.ensure_started(spec) == 0
    assert calls == ["initdb"]
    assert spec.sock_dir.is_dir()
    assert is_owner_private_directory(spec.sock_dir)


def test_ensure_started_rejects_symlink_socket_directory(tmp_path):
    target = tmp_path / "other-directory"
    target.mkdir()
    socket_dir = tmp_path / "cluster-socket"
    socket_dir.symlink_to(target, target_is_directory=True)
    spec = _spec(tmp_path, socket_dir=socket_dir)

    with pytest.raises(
        postgres_cluster.PostgresClusterError,
        match="not a private directory",
    ):
        postgres_cluster.ensure_started(spec)


@pytest.mark.skipif(
    shutil.which("initdb") is None,
    reason="system Postgres binaries not on PATH",
)
def test_live_lifecycle_on_scratch_root():
    """Real initdb/start/status/stop round-trip against a scratch root.

    The root is allocated directly under the OS temp dir, not pytest's
    ``tmp_path``: unix socket paths cap at ~103 bytes and the nested
    pytest tmp dir blows the limit on macOS.
    """
    scratch = Path(tempfile.mkdtemp(prefix="yoke-pgcore-", dir=shortest_temp_directory()))
    spec = _spec(
        scratch,
        superuser="lifecycleuser",
        server_settings=(("fsync", "off"),),
        stop_mode="immediate",
    )
    try:
        assert postgres_cluster.ensure_started(spec) == 0
        assert postgres_cluster.is_ready(spec)
        assert postgres_cluster.is_running(spec)
        # Idempotent re-entry: no error, still ready.
        assert postgres_cluster.ensure_started(spec) == 0
        probe = postgres_cluster.psql(spec, "SELECT 1")
        assert probe.returncode == 0
        assert probe.stdout.strip() == "1"
        assert postgres_cluster.stop(spec) == 0
        assert not postgres_cluster.is_ready(spec)
        assert not postgres_cluster.is_running(spec)
    finally:
        postgres_cluster.destroy(spec)
        shutil.rmtree(scratch, ignore_errors=True)
    assert not spec.root.exists()


@pytest.mark.parametrize(
    ("data_major", "server_line", "expected"),
    [
        ("16", "pg_ctl (PostgreSQL) 17.10\n", "data directory PG 16, server PG 17"),
        ("17", "pg_ctl (PostgreSQL) 17.10\n", None),
        ("16", "pg_ctl (PostgreSQL) 16.14 (Homebrew)\n", None),
        (
            "17", "pg_ctl (PostgreSQL) 16.14 (Homebrew)\n",
            "data directory PG 17, server PG 16",
        ),
    ],
)
def test_data_dir_major_mismatch_names_both_majors(
    tmp_path, monkeypatch, data_major, server_line, expected
):
    spec = _spec(tmp_path)
    spec.data_dir.mkdir(parents=True)
    (spec.data_dir / "PG_VERSION").write_text(f"{data_major}\n")
    monkeypatch.setattr(
        postgres_cluster, "_run", lambda *_a, **_k: _completed(server_line)
    )
    assert postgres_cluster.data_dir_major_mismatch(spec) == expected


def test_uninitialized_data_dir_is_never_a_mismatch(tmp_path):
    assert postgres_cluster.data_dir_major_mismatch(_spec(tmp_path)) is None


@pytest.mark.windows
def test_destroy_keeps_data_when_server_cannot_stop(monkeypatch, tmp_path):
    spec = _spec(tmp_path)
    spec.data_dir.mkdir(parents=True)
    marker = spec.data_dir / "PG_VERSION"
    marker.write_text("17\n", encoding="utf-8")
    monkeypatch.setattr(postgres_cluster, "stop", lambda selected: 1)
    assert postgres_cluster.destroy(spec) == 1
    assert marker.read_text(encoding="utf-8") == "17\n"
