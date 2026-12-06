"""Real installation and two upgrades from a loopback distribution.

It runs in CI and in steering-approved native-Windows lab runs as a normal
desktop user. On Windows it also checks, after each install and update, that
the installer gave the new release folder its access.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from yoke_contracts import platform_fs
from yoke_core.tools import package_index
from yoke_core.tools.build_release import build_product_wheels
from yoke_core.tools.commit_release_identity import identity
from yoke_core.tools.release_artifacts import materialize_release_artifacts


def run(argv, *, env=None, cwd=None):
    result = subprocess.run(
        argv, env=env, cwd=cwd, text=True, capture_output=True, timeout=1200
    )
    if result.returncode:
        raise RuntimeError(
            f"installer_ci_failed: {argv}: {result.stdout}\n{result.stderr}; fix the installer and rerun this workflow."
        )
    return result.stdout.strip()


def status_problem(payload):
    """Return why a `yoke status --json` payload shows a broken install, or None."""
    unexpected = [
        row
        for row in payload.get("issues", [])
        if row.get("severity") == "error"
        and row.get("code")
        not in {
            "machine_not_set_up",
            "connections_required",
            "active_env_required",
            "active_env",
            "schema_version",
        }
    ]
    if unexpected or not payload.get("runtime", {}).get("package_versions", {}).get(
        "yoke-cli"
    ):
        return f"{payload}"
    return None


def status(argv, env, cwd):
    result = subprocess.run(
        argv, env=env, cwd=cwd, text=True, capture_output=True, timeout=120
    )
    payload = json.loads(result.stdout)
    if status_problem(payload):
        raise RuntimeError(
            f"installer_ci_status_failed: {argv}: {payload}; repair the installed product and rerun."
        )
    print(
        f"Proved {argv}: {payload['runtime']['package_versions']['yoke-cli']}",
        flush=True,
    )


# uv's minor-version link (cpython-3.12-<platform>) is a junction on Windows
# that OpenSSH sessions cannot follow; tool environments name the patch.
MINOR_LINK = re.compile(r"cpython-\d+\.\d+-")


def assert_patch_python_homes(tools: Path):
    homes = {}
    for config in tools.rglob("pyvenv.cfg"):
        for line in config.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "home":
                homes[str(config)] = value.strip()
    assert homes, f"no tool environment found under {tools}"
    linked = {path: home for path, home in homes.items() if MINOR_LINK.search(home)}
    assert not linked, f"tool environments use uv's minor-version link: {linked}"


class _QuietHandler(SimpleHTTPRequestHandler):
    """Serve the publication without a log line per request, so the proof's own output stays readable."""

    def log_message(self, format, *args):
        pass


def deepest_path_length(root: Path) -> int:
    """Return the longest file path under root, as Windows counts it against MAX_PATH."""
    top = platform_fs.extended_length_path(root)
    hidden = len(top) - len(os.path.abspath(root))
    return max(
        (len(os.path.join(folder, name)) - hidden for folder, _dirs, files in os.walk(top) for name in files),
        default=0,
    )


def remove_proof_tree(root: Path) -> None:
    """Remove the proof's folder through the extended-length path; report, never raise, what is left."""

    def clear_read_only(function, failed, _error):
        os.chmod(failed, 0o700)
        function(failed)

    hook = "onexc" if sys.version_info >= (3, 12) else "onerror"
    try:
        shutil.rmtree(platform_fs.extended_length_path(root), **{hook: clear_read_only})
    except OSError as exc:
        print(f"installer_proof_cleanup_incomplete: {root}: {exc}; delete that folder by hand.", file=sys.stderr)


@contextmanager
def loopback_publication(root: Path):
    """Serve a release publication folder on loopback and yield (folder, origin)."""
    publication = root / "public"
    publication.mkdir()
    handler = functools.partial(_QuietHandler, directory=str(publication))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield publication, f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def publish_release(source: Path, root: Path, number: int, origin: str, publication: Path):
    """Commit a fixture release in the disposable clone and publish it."""
    # Disposable clone commits yield real commit-clock versions.
    clock = (datetime.now(timezone.utc) + timedelta(minutes=number)).isoformat()
    commit_env = dict(os.environ, GIT_AUTHOR_DATE=clock, GIT_COMMITTER_DATE=clock)
    run(
        [
            "git",
            "-c",
            "user.name=Installer CI",
            "-c",
            "user.email=installer@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "Installer fixture release",
        ],
        env=commit_env,
        cwd=source,
    )
    sha = run(["git", "rev-parse", "HEAD"], cwd=source)
    # Public installation consumes portable product wheels and resolves
    # dependencies on the target. The separate release factory owns
    # offline server wheelhouse validation, which runs on Linux.
    wheels = build_product_wheels(repo_root=source, wheelhouse=root / f"wheels-{number}")
    build = materialize_release_artifacts(
        records=package_index.read_wheel_records(wheels),
        output_root=root / f"release-{number}",
        version=identity(source, sha)["release_version"],
        base_url=origin,
        source_commit=sha,
        channel="stable",
        generated_at=datetime.now(timezone.utc),
        installer_asset_dir=source / "packaging/public-installer",
        aws_bootstrap_asset_dir=source / "packaging/aws",
    )
    shutil.copytree(build.paths.output_root, publication, dirs_exist_ok=True)
    return build


@contextmanager
def preserved_windows_user_path():
    """Keep CI's user registry Path: restore its exact value and type afterwards."""
    if sys.platform != "win32":
        yield
        return
    import winreg

    old_path = None
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            old_path = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            pass
    try:
        yield
    finally:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE
        ) as key:
            if old_path is None:
                try:
                    winreg.DeleteValue(key, "Path")
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(key, "Path", 0, old_path[1], old_path[0])


def install_with_native_installer(publication: Path, env, home: Path):
    if sys.platform == "win32":
        run(
            ["powershell.exe", "-NoProfile", "-File", str(publication / "install.ps1"), "--no-setup"],
            env=env,
            cwd=home,
        )
    else:
        run(["sh", str(publication / "install"), "--yes", "--no-setup"], env=env, cwd=home)


def assert_release_access(root: Path, version: str):
    """Require the installer's release access on the release that ``current`` names."""
    from runtime.api.tools.windows_release_acl_check import current_user_sid, release_access_problems

    name = (root / "current").read_text(encoding="utf-8").strip()
    generation = root / "releases" / name
    try:
        if not name.startswith(f"{version}-") or name != Path(name).name:
            problems = [f"current names {name!r}, not a release folder for {version}"]
        else:
            problems = release_access_problems(generation, current_user_sid())
    except OSError as exc:
        problems = [f"could not read the release access: {exc}"]
    if problems:
        raise RuntimeError(
            f"installer_proof_release_access_failed: {generation}: {'; '.join(problems)}; fix the "
            "installer's Windows release access and rerun."
        )
    print(f"Proved release access: {generation.name}", flush=True)


def prove(root: Path):
    checkout = Path(__file__).resolve().parents[3]
    source = root / "source"
    run(["git", "clone", "--shared", str(checkout), str(source)])
    home = root / "home"
    home.mkdir()
    bindir = home / ".local/bin"
    yoke = bindir / ("yoke.cmd" if sys.platform == "win32" else "yoke")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("YOKE_", "UV_TOOL_", "XDG_"))
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        YOKE_MACHINE_HOME=str(home / ".yoke"),
        UV_TOOL_DIR=str(home / "tools"),
        UV_TOOL_BIN_DIR=str(bindir),
        YOKE_INSTALL_YES="1",
        YOKE_NO_SETUP="1",
        PATH=str(bindir) + os.pathsep + os.environ["PATH"],
    )
    # The installer and doctor still exercise the real user registry.
    with loopback_publication(root) as (publication, origin), preserved_windows_user_path():
        env["YOKE_INSTALL_BASE_URL"] = origin
        try:
            for number in range(3):
                build = publish_release(source, root, number, origin, publication)
                if number == 0:
                    install_with_native_installer(publication, env, home)
                else:
                    run([str(yoke), "update", "--json"], env=env, cwd=home)
                installed = run([str(yoke), "--version"], env=env, cwd=home)
                if installed != build.version:
                    raise RuntimeError(f"installer_ci_version_mismatch: yoke --version gave {installed}, "
                                       f"not {build.version}; fix the installer and rerun.")
                assert_patch_python_homes(home / "tools")
                if sys.platform == "win32":
                    assert_release_access(home / "tools/yoke-cli-releases", build.version)
                    print(f"Deepest installed path: {deepest_path_length(home / 'tools')} characters", flush=True)
                if sys.platform == "win32":
                    status(
                        ["powershell.exe", "-NoProfile", "-Command", "yoke status --json"],
                        env,
                        home,
                    )
                    status(["cmd.exe", "/d", "/c", "yoke status --json"], env, home)
                    bash = Path(os.environ["ProgramFiles"]) / "Git/bin/bash.exe"
                    status(
                        [str(bash), "--noprofile", "--norc", "-c", "yoke status --json"],
                        env,
                        home,
                    )
                else:
                    status([str(yoke), "status", "--json"], env, home)
        finally:
            if yoke.exists():
                run([str(yoke), "hook", "resident", "stop"], env=env, cwd=home)


def main() -> int:
    # A short prefix keeps the test home near a real install's depth under MAX_PATH.
    root = Path(tempfile.mkdtemp(prefix="yip-", dir=os.environ.get("RUNNER_TEMP")))
    print(f"Installer proof root: {root}", flush=True)
    try:
        prove(root)
    except (AssertionError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"installer_proof_failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        remove_proof_tree(root)
    print("Installer proof passed: install and two updates.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
