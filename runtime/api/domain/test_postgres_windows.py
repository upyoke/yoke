"""Native Windows engine resolution and helper process regressions."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tarfile

import pytest

from yoke_contracts import platform_process_windows
from yoke_contracts.owner_private_path import is_owner_private_directory
from yoke_contracts.platform_fs import extended_length_path, remove_tree
from yoke_core.domain import postgres_binaries, postgres_cluster_process


pytestmark = pytest.mark.windows


def test_windows_executables_and_installed_engine(monkeypatch, tmp_path):
    monkeypatch.setattr(postgres_cluster_process, "_WINDOWS", True)
    monkeypatch.setattr(postgres_binaries, "_WINDOWS", True)
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(tmp_path / "profile with spaces"))
    binary = postgres_binaries.version_dir() / "bin"
    binary.mkdir(parents=True)
    (binary / "initdb.exe").touch()
    assert postgres_binaries.installed_bin_dir() == binary
    assert postgres_cluster_process.executable(binary, "initdb") == str(binary / "initdb.exe")
    assert postgres_cluster_process.executable(None, "pg_ctl") == "pg_ctl.exe"


def test_helper_does_not_wait_for_grandchild_to_close_output(tmp_path):
    release = tmp_path / "release-child"
    child = (
        "import pathlib,time; "
        f"p=pathlib.Path({str(release)!r}); "
        "deadline=time.monotonic()+10; "
        "exec('while not p.exists() and time.monotonic()<deadline: time.sleep(.02)')"
    )
    script = (
        "import subprocess,sys; "
        f"subprocess.Popen([sys.executable, '-c', {child!r}]); "
        "print('helper exited')"
    )
    try:
        result = postgres_cluster_process._run([sys.executable, "-c", script], timeout=3)
        assert result.returncode == 0
        assert result.stdout.strip() == "helper exited"
    finally:
        release.touch()


def test_helper_timeout_names_recovery(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 0.1)
    monkeypatch.setattr(postgres_cluster_process.terminal_detached_process, "run", timeout)
    result = postgres_cluster_process._run(["pg_ctl", "start"])
    assert result.returncode != 0
    assert "postgres_process_timeout" in result.stderr
    assert "server.log" in result.stderr


@pytest.mark.parametrize(("windows", "server", "outside"), [
    (True, True, True), (True, False, False), (False, True, False),
])
def test_only_the_windows_server_start_leaves_the_callers_job_and_console(monkeypatch, windows, server, outside):
    calls = []

    def record(name):
        def run(argv, **kwargs):
            calls.append((name, kwargs))
            return subprocess.CompletedProcess(argv, 0)
        return run
    monkeypatch.setattr(postgres_cluster_process, "_WINDOWS", windows)
    monkeypatch.setattr(postgres_cluster_process.terminal_detached_process, "run", record("detached"))
    monkeypatch.setattr(platform_process_windows, "run_surviving_job_close", record("outside"))
    postgres_cluster_process._run(["pg_ctl", "start"], server=server)
    ((name, kwargs),) = calls
    assert name == ("outside" if outside else "detached")
    assert kwargs.get("creationflags") == (0x08000000 if outside else None)  # own hidden console
    if outside:
        assert kwargs["stdin"] is subprocess.DEVNULL


def test_denied_breakaway_is_a_named_refusal(monkeypatch):
    def denied(*args, **kwargs):
        error = PermissionError(13, "Access is denied")
        error.winerror = 5
        raise error
    monkeypatch.setattr(postgres_cluster_process, "_WINDOWS", True)
    monkeypatch.setattr(postgres_cluster_process.terminal_detached_process, "run", denied)
    monkeypatch.setattr(platform_process_windows, "run_surviving_job_close", denied)
    result = postgres_cluster_process._run(["pg_ctl", "start"], server=True)
    assert result.returncode == 1
    assert result.stderr.startswith("postgres_job_breakaway_denied:")
    with pytest.raises(PermissionError):
        postgres_cluster_process._run(["psql"])


@pytest.mark.parametrize(("flags", "refused"), [("0", False), ("1024", False), ("8192", True), ("", True)])
def test_server_start_reads_the_job_its_probe_stayed_in(monkeypatch, flags, refused):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs["creationflags"]))
        return subprocess.CompletedProcess(argv, 0, flags, "")

    def win_error(code):
        error = PermissionError(13, "Access is denied")
        error.winerror = code
        return error
    monkeypatch.setattr(platform_process_windows.subprocess, "run", run)
    monkeypatch.setattr(platform_process_windows.ctypes, "WinError", win_error, raising=False)
    if refused:
        with pytest.raises(OSError):
            platform_process_windows.run_surviving_job_close(["pg_ctl"], creationflags=0x08000000)
    else:
        platform_process_windows.run_surviving_job_close(["pg_ctl"], creationflags=0x08000000)
    # A refusal never starts the server; otherwise it starts exactly as the probe did.
    assert [argv[0] for argv, _ in calls[1:]] == ([] if refused else ["pg_ctl"])
    assert {seen for _, seen in calls} == {0x01000000 | 0x08000000}


def test_unreadable_job_is_a_named_refusal(monkeypatch):
    def unreadable(*args, **kwargs):
        raise OSError(f"{platform_process_windows.JOB_INSPECTION_FAILED}: probe failed; retry")
    monkeypatch.setattr(postgres_cluster_process, "_WINDOWS", True)
    monkeypatch.setattr(platform_process_windows, "run_surviving_job_close", unreadable)
    result = postgres_cluster_process._run(["pg_ctl", "start"], server=True)
    assert result.returncode == 1
    assert result.stderr.startswith("process_job_inspection_failed:")


def test_missing_dll_hint_names_vc_runtime_first(monkeypatch):
    monkeypatch.setattr(
        postgres_cluster_process.terminal_detached_process,
        "run",
        lambda argv, **kw: subprocess.CompletedProcess(argv, 0xC0000135),
    )
    stderr = postgres_cluster_process._run(["initdb"]).stderr
    assert "embedded_postgres_load_failed" in stderr
    runtime = stderr.index("vcruntime140.dll, vcruntime140_1.dll, msvcp140.dll")
    repair = stderr.index("yoke local-postgres start")
    assert runtime < repair < stderr.index("owner access")


def test_windows_archive_directories_use_owner_private_creation(monkeypatch, tmp_path):
    payload = tmp_path / "payload"
    (payload / "bin").mkdir(parents=True)
    (payload / "bin" / "initdb.exe").touch()
    archive = tmp_path / "engine.tar.gz"
    with tarfile.open(archive, "w:gz") as stream:
        stream.add(payload, arcname="postgresql")
    created = []
    real_create = postgres_binaries.create_owner_private_directory
    def create(path):
        created.append(Path(path).name)
        return real_create(path)
    monkeypatch.setattr(postgres_binaries, "_WINDOWS", True)
    monkeypatch.setattr(postgres_binaries, "create_owner_private_directory", create)
    staging = tmp_path / "staging"
    staging.mkdir()
    dest = tmp_path / "installed"
    postgres_binaries._unpack_release(archive, staging, dest)
    assert (dest / "bin" / "initdb.exe").is_file()
    assert {"extracted", "postgresql", "bin"} <= set(created)


@pytest.mark.windows_only(reason="requires native Windows extended paths and directory ACLs")
@pytest.mark.parametrize("deep_home", [False, True], ids=["short-home", "deep-home"])
def test_fetch_postgres_on_windows_paths(monkeypatch, tmp_path, deep_home):
    home = tmp_path / "home"
    if deep_home:
        home = home / ("profile-" + "x" * 145)
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    # The test exercises the engine archive only and makes no runtime downloads.
    monkeypatch.setattr(
        postgres_binaries.windows_vc_runtime_install, "ensure_runtime",
        lambda *_args, **_kwargs: None,
    )
    version, target = "9.9.9", "x86_64-pc-windows-msvc"
    releases = tmp_path / "releases"
    release = releases / version
    release.mkdir(parents=True)
    archive = release / postgres_binaries.release_asset_name(version, target)
    top = archive.name.removesuffix(".tar.gz")
    directory_name = "share/tsearch_data"
    filename = f"extension-{'x' * 85}.sql" if deep_home else "extension.sql"
    member = f"{directory_name}/{filename}"
    payload = b"select 1;"
    directory_mtime = 1_600_000_000
    with tarfile.open(archive, "w:gz") as stream:
        for name in (top, f"{top}/bin", f"{top}/share", f"{top}/{directory_name}"):
            directory = tarfile.TarInfo(name)
            directory.type = tarfile.DIRTYPE
            directory.mtime = directory_mtime
            stream.addfile(directory)
        for name in ("bin/initdb.exe", member):
            entry = tarfile.TarInfo(f"{top}/{name}")
            entry.size = len(payload)
            stream.addfile(entry, io.BytesIO(payload))
    archive.with_suffix(".gz.sha256").write_text(
        hashlib.sha256(archive.read_bytes()).hexdigest(), encoding="ascii",
    )

    # Hosted runners can opt into long paths. Assert the path at the write
    # boundary so a regression fails even there, without changing host policy.
    original_makefile = tarfile.TarFile.makefile
    original_utime = tarfile.TarFile.utime
    extended_prefix = "\\\\?\\"
    metadata_targets = []

    def check_write(stream, entry, targetpath):
        if entry.name == f"{top}/{member}":
            assert (len(targetpath.removeprefix(extended_prefix)) >= 260) == deep_home
            assert targetpath.startswith(extended_prefix)
        return original_makefile(stream, entry, targetpath)

    def check_utime(stream, entry, targetpath):
        if entry.isdir() and entry.name.endswith("tsearch_data"):
            assert targetpath.startswith(extended_prefix)
            assert "/" not in targetpath
            metadata_targets.append(targetpath)
        return original_utime(stream, entry, targetpath)

    monkeypatch.setattr(tarfile.TarFile, "makefile", check_write)
    monkeypatch.setattr(tarfile.TarFile, "utime", check_utime)
    dest = postgres_binaries.version_dir(version)
    installed = Path(extended_length_path(dest / member))
    binaries_root = Path(extended_length_path(dest.parent))
    assert (len(str(dest / member)) >= 260) == deep_home
    try:
        for _ in range(2):
            assert postgres_binaries.fetch_binaries(
                version, target, base_url=releases.as_uri(),
            ) == dest / "bin"
            assert installed.read_bytes() == payload
            assert is_owner_private_directory(installed.parent)
            assert installed.parent.stat().st_mtime == directory_mtime
            assert list(binaries_root.glob(".fetch-*")) == []
            # A second promotion must remove the old tree.
            installed.write_bytes(b"stale")
        assert len(metadata_targets) == 2
    finally:
        remove_tree(extended_length_path(home))


def test_windows_tar_filter_rejects_directory_outside_destination(tmp_path):
    directory = tarfile.TarInfo("../outside")
    directory.type = tarfile.DIRTYPE
    with pytest.raises(tarfile.OutsideDestinationError):
        postgres_binaries._windows_tar_filter(directory, str(tmp_path))
