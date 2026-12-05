"""Machine inventory never tears down source installs or unsafe homes."""

import json
import subprocess
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke_cli.config import machine_uninstall_inventory as inventory
from yoke_cli.config import machine_uninstall_workers as workers
from yoke_cli.project_install.files import MANIFEST_REL
from yoke_contracts import platform_process
from yoke_contracts.owner_private_path import create_owner_private_directory
from yoke_contracts.process_ancestry import process_start_time


@pytest.fixture
def machine(tmp_path, monkeypatch):
    home = tmp_path / "machine"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    monkeypatch.setenv("YOKE_MACHINE_CONFIG_FILE", str(home / "config.json"))
    monkeypatch.setattr(
        inventory.install_binding, "detect", lambda: {"kind": "packaged-wheel"}
    )
    monkeypatch.setattr(
        inventory.local_universe_setup, "local_cluster_initialized", lambda: False
    )
    monkeypatch.setattr(inventory, "_self_host_directories", lambda: ((), ""))
    return home


def test_source_checkout_refuses_before_machine_reads(monkeypatch):
    monkeypatch.setattr(
        inventory.install_binding,
        "detect",
        lambda: {
            "kind": inventory.install_binding.KIND_SOURCE_CHECKOUT,
            "checkout_root": "/source/yoke",
        },
    )
    monkeypatch.setattr(
        inventory.machine_config,
        "load_config",
        lambda *args: pytest.fail("no config read"),
    )
    with pytest.raises(inventory.UninstallError, match="uninstall_source_checkout"):
        inventory.inspect()


def test_only_registered_installed_checkouts_are_listed(machine, tmp_path):
    project, other = tmp_path / "project", tmp_path / "other"
    manifest = project / MANIFEST_REL
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}")
    (machine / "config.json").write_text(
        json.dumps(
            {
                "active_env": "local",
                "connection_projects": {
                    "local": [
                        {"checkout": str(project), "project_id": 1},
                        {"checkout": str(other), "project_id": 2},
                    ]
                },
                "connections": {
                    "one": {"transport": "https"},
                    "admin": {"transport": "local-postgres", "protected": True},
                },
            }
        )
    )
    result = inventory.inspect()
    assert result.projects == (project,)
    assert result.relay_envs == ("one",)
    assert not result.owns_data


@pytest.mark.parametrize("kind", ["user_home", "parent_of_checkout", "symlink"])
def test_unsafe_home_refuses(tmp_path, kind):
    home = tmp_path / "machine"
    home.mkdir()
    projects = []
    if kind == "user_home":
        home = Path.home()
    elif kind == "parent_of_checkout":
        projects = [home / "repo"]
    else:
        link = tmp_path / "link"
        link.symlink_to(home, target_is_directory=True)
        home = link
    with pytest.raises(
        inventory.UninstallError, match="uninstall_(unsafe_home|home_symlink)"
    ):
        inventory._assert_safe_home(home, projects)


def test_inventory_is_read_only(machine):
    machine.chmod(0o700)
    before = machine.stat().st_mode
    inventory.inspect()
    assert machine.stat().st_mode == before


@pytest.mark.parametrize("matches", [False, True])
def test_local_connection_inventory_reads_stored_dsn(machine, monkeypatch, matches):
    expected = "postgresql://localhost/owned"
    credential = machine / "local.dsn"
    credential.write_text(expected if matches else "postgresql://localhost/other")
    credential.chmod(0o600)
    (machine / "config.json").write_text(
        json.dumps(
            {
                "connections": {
                    "local": {
                        "transport": "local-postgres",
                        "credential_source": {
                            "kind": inventory.schema.CREDENTIAL_KIND_DSN_FILE,
                            "path": str(credential),
                        },
                    }
                }
            }
        )
    )
    monkeypatch.setattr(
        inventory.local_universe_setup, "local_cluster_initialized", lambda: True
    )
    monkeypatch.setattr(
        inventory.local_universe_setup,
        "_engine",
        lambda: SimpleNamespace(local_dsn=lambda: expected),
    )

    result = inventory.inspect()

    assert result.local_universe
    assert result.owns_data
    assert result.local_env == ("local" if matches else None)


def test_docker_inventory_uses_self_host_marker_and_compose_path(tmp_path, monkeypatch):
    directory = tmp_path / "server"
    directory.mkdir()
    (directory / inventory.bundle.COMPOSE_FILE_NAME).write_text("services: {}")
    calls = []
    monkeypatch.setattr(inventory.shutil, "which", lambda name: "/bin/docker")

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(
            args, 0, "abc\n" if "ps" in args else str(directory) + "\n", ""
        )

    monkeypatch.setattr(inventory.subprocess, "run", run)
    directories, error = inventory._self_host_directories()
    assert directories == (str(directory),)
    assert not error
    assert "YOKE_SERVER_MODE=self-host" in calls[1][3]
    assert "com.docker.compose.project.working_dir" in calls[1][3]
    assert inventory._bundle_directories(directories) == (directory,)
    with pytest.raises(inventory.UninstallError, match="uninstall_bundle_missing"):
        inventory._bundle_directories((str(tmp_path / "gone"),))


@pytest.mark.windows
def test_native_windows_reports_docker_bundles_as_wsl_hosted(machine, monkeypatch):
    monkeypatch.setattr(inventory, "_NATIVE_WINDOWS", True)
    monkeypatch.setattr(
        inventory, "_self_host_directories", lambda: (("/home/ada/server",), "")
    )
    monkeypatch.setattr(
        inventory.teardown,
        "bundle_connect_url",
        lambda directory: pytest.fail("a WSL bundle path is not readable here"),
    )
    result = inventory.inspect()
    assert result.wsl_bundles == ("/home/ada/server",)
    assert result.bundles == ()
    assert not result.owns_data


@pytest.mark.windows
def test_home_permissions_come_from_the_owner_check(machine, monkeypatch):
    checked = []
    monkeypatch.setattr(
        inventory.owner_private_path,
        "is_others_unwritable_directory",
        lambda path: checked.append(path) or False,
    )
    with pytest.raises(inventory.UninstallError, match="uninstall_home_permissions"):
        inventory._assert_safe_home(machine, [])
    assert checked == [machine]


@pytest.mark.posix_only(reason="POSIX machine home mode bits")
@pytest.mark.parametrize("mode", [0o755, 0o775, 0o777])
def test_uninstall_home_refuses_other_writers(machine, mode):
    machine.chmod(mode)
    if mode == 0o755:
        assert inventory.inspect().home == machine
    else:
        with pytest.raises(inventory.UninstallError, match="uninstall_home_permissions"):
            inventory.inspect()
    assert stat.S_IMODE(machine.stat().st_mode) == mode


@pytest.mark.windows_only(reason="native Windows DACLs distinguish read and modify grants")
@pytest.mark.parametrize("access", ["RX", "M"])
def test_uninstall_home_permissions_allow_shared_reads(tmp_path, machine, monkeypatch, access):
    home = create_owner_private_directory(tmp_path / "private-machine")
    monkeypatch.setenv("YOKE_MACHINE_HOME", str(home))
    monkeypatch.setenv("YOKE_MACHINE_CONFIG_FILE", str(home / "config.json"))
    subprocess.run(
        ["icacls", str(home), "/grant", f"*S-1-5-32-545:(OI)(CI)({access})"], check=True
    )
    if access == "RX":
        assert inventory.inspect().home == home
    else:
        with pytest.raises(inventory.UninstallError, match="uninstall_home_permissions"):
            inventory.inspect()


@pytest.mark.windows
def test_temp_directory_inside_home_refuses_before_removal(machine, monkeypatch):
    monkeypatch.setattr(
        inventory.machine_uninstall_detached.tempfile,
        "gettempdir",
        lambda: str(machine / "tmp"),
    )
    with pytest.raises(inventory.UninstallError, match="uninstall_temp_inside_home"):
        inventory._assert_safe_home(machine, [])


def test_docker_failure_is_named_without_dumping_secret_streams(monkeypatch):
    monkeypatch.setattr(inventory.shutil, "which", lambda name: "/bin/docker")
    monkeypatch.setattr(
        inventory.subprocess,
        "run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args, 1, "", "sensitive environment"
        ),
    )
    directories, error = inventory._self_host_directories()
    assert directories == ()
    assert "uninstall_docker_inventory_failed" in error
    assert "sensitive" not in error


@pytest.mark.parametrize(
    ("api_url", "expected"),
    [
        ("https://cloud.upyoke.com", ""),
        ("http://127.0.0.1:8765", "uninstall_docker_inventory_failed"),
        ("http://localhost:8765", "uninstall_docker_inventory_failed"),
        ("http://[::1]:8765", "uninstall_docker_inventory_failed"),
    ],
)
def test_docker_failure_matters_only_with_a_self_host_connection(
    machine, monkeypatch, api_url, expected
):
    (machine / "config.json").write_text(
        json.dumps({"connections": {"one": {"transport": "https", "api_url": api_url}}})
    )
    monkeypatch.setattr(
        inventory,
        "_self_host_directories",
        lambda: (
            (),
            "uninstall_docker_inventory_failed: start Docker and retry uninstall.",
        ),
    )
    result = inventory.inspect()
    assert result.discovery_error.startswith(expected) and (
        bool(result.discovery_error) == bool(expected)
    )


@pytest.mark.parametrize("stale_identity", [False, True])
def test_worker_stop_checks_process_identity_before_signalling(
    tmp_path, monkeypatch, stale_identity
):
    from yoke_harness import session_launch_handles

    handles = tmp_path / "handles"
    handles.mkdir()
    monkeypatch.setattr(
        session_launch_handles, "native_handle_directory", lambda: handles
    )
    monkeypatch.setattr(workers.machine_config, "cache_dir", lambda: tmp_path / "cache")
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 10
        started = process_start_time(process.pid)
        while started is None and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
            started = process_start_time(process.pid)
        assert started is not None, (
            f"PID {process.pid} never appeared with a start identity "
            f"(exit status: {process.poll()})"
        )
        record = {
            "pid": process.pid,
            "process_start_time": str(float(started) + 1) if stale_identity else started,
        }
        assert record["process_start_time"]
        (handles / "owned.json").write_text(json.dumps(record))
        workers.stop(())
        if stale_identity:
            assert process.poll() is None
        else:
            process.wait(timeout=10)
            assert not platform_process.pid_alive(process.pid, float(started))
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def test_worker_stop_refuses_its_own_process_group(tmp_path, monkeypatch):
    from yoke_harness import session_launch_handles

    handles = tmp_path / "handles"
    handles.mkdir()
    monkeypatch.setattr(
        session_launch_handles, "native_handle_directory", lambda: handles
    )
    monkeypatch.setattr(workers.machine_config, "cache_dir", lambda: tmp_path / "cache")
    (handles / "shared.json").write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "process_start_time": process_start_time(os.getpid()),
            }
        )
    )
    with pytest.raises(inventory.UninstallError, match="shared_process_group"):
        workers.stop(())
