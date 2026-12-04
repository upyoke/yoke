"""CI-only proof: can a standard Windows account use a Yoke release an administrator installed?

The administrator installs, then updates, Yoke into a home folder that the
temporary standard account fully controls, as the existing installer proof
does. After each, the account reads the install and runs Yoke. Every check
reports pass or fail with the exact error; any failure fails the step.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from yoke_contracts.owner_private_path import create_owner_private_directory

from runtime.api.tools.prove_public_installer import (
    install_with_native_installer,
    loopback_publication,
    preserved_windows_user_path,
    publish_release,
    run,
    status_problem,
)
from runtime.api.tools.windows_standard_user import StandardUser


CHECK_SCRIPT = Path(__file__).with_name("windows_standard_user_checks.ps1")
LAUNCH_CONTROL_EXIT = 7
SYSTEM_VARIABLES = (
    "SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS", "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "CommonProgramFiles",
)
READ_CHECKS = ("control file", "yoke.cmd shim", "current pointer", "launcher pointer", "releases folder",
               "release folder", "release lease")


class Inconclusive(RuntimeError):
    pass


def _home_variables(home):
    variables = {
        "HOME": home, "USERPROFILE": home, "APPDATA": home / "AppData/Roaming",
        "LOCALAPPDATA": home / "AppData/Local", "TEMP": home / "tmp", "TMP": home / "tmp",
        "YOKE_MACHINE_HOME": home / ".yoke", "UV_TOOL_DIR": home / "tools",
        "UV_TOOL_BIN_DIR": home / "bin", "UV_PYTHON_INSTALL_DIR": home / "python",
        "UV_PYTHON_BIN_DIR": home / "python-bin", "UV_CACHE_DIR": home / "uv-cache",
    }
    return {key: str(value) for key, value in variables.items()}


def _security_descriptor(path):
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", "(Get-Acl -LiteralPath $env:YOKE_ACL_PATH).Sddl"],
        env={**os.environ, "YOKE_ACL_PATH": str(path)},
        stdout=subprocess.PIPE, text=True, check=True, timeout=30,
    )
    return result.stdout.strip()


def _generation(home, version):
    releases = home / "tools/yoke-cli-releases/releases"
    matches = [path for path in releases.iterdir() if path.is_dir() and path.name.startswith(f"{version}-")]
    if len(matches) != 1:
        raise Inconclusive(f"Expected one release folder for {version}, found {len(matches)}.")
    return releases, matches[0]


def _record_release(generation, yoke):
    for label, path in (("release folder", generation), ("release lease", generation / "lease")):
        print(f"{label} security descriptor: {_security_descriptor(path)}", flush=True)
    for label, path in (("release pyvenv.cfg", generation / "tools/yoke-cli/pyvenv.cfg"), ("yoke.cmd", yoke)):
        text = path.read_text(encoding="utf-8").strip() if path.exists() else "missing"
        print(f"{label}:\n{text}", flush=True)


def _status_verdict(run_report):
    try:
        problem = status_problem(json.loads(run_report["stdout"]))
    except ValueError as error:
        problem = f"no status JSON ({error})"
    detail = f"exit {run_report['exit']}: {problem}; stderr: {run_report['stderr']}"
    return problem is None, detail


def _check_as_user(user, user_env, home, action, version, releases, generation, yoke):
    report_path = home / f"check-{action}.json"
    env = {
        **user_env,
        "YOKE_CHECK_REPORT": str(report_path), "YOKE_CHECK_CONTROL": str(home / "control"),
        "YOKE_CHECK_YOKE": str(yoke), "YOKE_CHECK_RELEASES": str(releases),
        "YOKE_CHECK_GENERATION": str(generation),
    }
    script = home / CHECK_SCRIPT.name
    exit_code = user.run(
        # CreateProcessWithLogonW does not search PATH for the application name.
        [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        env, home,
    )
    if not report_path.exists():
        raise Inconclusive(f"The standard account's {action} checks wrote no report (exit {exit_code:#x}).")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
        print(f"Standard account report after {action}: {json.dumps(report, indent=2)}", flush=True)
        account = report["account"]
        if account["administrators_present"] or not account["medium_integrity"]:
            raise Inconclusive(f"The checks did not run as a medium-integrity standard user: {account}")
        verdicts = [(label, report[label]["result"] == "opened", report[label].get("error", ""))
                    for label in READ_CHECKS]
        version_run = report["yoke --version"]
        verdicts.append(("yoke --version",
                         version_run["exit"] == 0 and version_run["stdout"].strip() == version,
                         f"exit {version_run['exit']}: {version_run['stdout']}; stderr: {version_run['stderr']}"))
        verdicts.append(("yoke status --json", *_status_verdict(report["yoke status --json"])))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Inconclusive(f"The standard account's {action} report is unreadable: {error!r}") from error
    for label, passed, detail in verdicts:
        print(f"{'PASS' if passed else 'FAIL'} after {action}: {label}" + ("" if passed else f": {detail}"),
              flush=True)
    return [f"{action}: {label}" for label, passed, _ in verdicts if not passed]


def prove(root, user):
    checkout = Path(__file__).resolve().parents[3]
    source = root / "source"
    run(["git", "clone", "--shared", str(checkout), str(source)])
    home = root / "home"
    variables = _home_variables(home)
    for key in ("APPDATA", "LOCALAPPDATA", "TEMP"):
        Path(variables[key]).mkdir(parents=True)
    (home / "control").write_text("control", encoding="utf-8")
    shutil.copyfile(CHECK_SCRIPT, home / CHECK_SCRIPT.name)
    bindir = Path(variables["UV_TOOL_BIN_DIR"])
    yoke = bindir / "yoke.cmd"
    admin_env = {key: value for key, value in os.environ.items()
                 if not key.startswith(("YOKE_", "UV_", "XDG_"))}
    admin_env.update(variables, YOKE_INSTALL_YES="1", YOKE_NO_SETUP="1",
                     PATH=str(bindir) + os.pathsep + os.environ["PATH"])
    system = Path(os.environ["SystemRoot"])
    uv = shutil.which("uv")
    if uv is None:
        raise Inconclusive("uv is not on PATH; the workflow's locked environment step installs it.")
    # Give the account uv alone, not the checkout's virtual environment that holds it.
    uv_bin = home / "uv-bin"
    uv_bin.mkdir()
    shutil.copy2(uv, uv_bin / "uv.exe")
    user_path = [bindir, uv_bin, system / "System32", system,
                 system / "System32/WindowsPowerShell/v1.0", system / "System32/Wbem"]
    user_env = {key: os.environ[key] for key in SYSTEM_VARIABLES if key in os.environ}
    user_env.update(variables, PATH=os.pathsep.join(str(path) for path in user_path))
    powershell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    exit_code = user.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command",
                          f"exit {LAUNCH_CONTROL_EXIT}"], user_env, home)
    if exit_code != LAUNCH_CONTROL_EXIT:
        raise Inconclusive(f"The standard account could not start PowerShell (exit {exit_code:#x}).")
    failures = []
    with loopback_publication(root) as (publication, origin), preserved_windows_user_path():
        admin_env["YOKE_INSTALL_BASE_URL"] = origin
        try:
            for number, action in enumerate(("install", "update")):
                build = publish_release(source, root, number, origin, publication)
                if number == 0:
                    install_with_native_installer(publication, admin_env, home)
                else:
                    run([str(yoke), "update", "--json"], env=admin_env, cwd=home)
                admin_version = run([str(yoke), "--version"], env=admin_env, cwd=home)
                if admin_version != build.version:
                    raise Inconclusive(f"Administrator yoke --version gave {admin_version}, not {build.version}.")
                print(f"Administrator {action} works: yoke --version {admin_version}", flush=True)
                releases, generation = _generation(home, build.version)
                _record_release(generation, yoke)
                failures += _check_as_user(user, user_env, home, action, build.version, releases,
                                           generation, yoke)
        finally:
            if yoke.exists():
                run([str(yoke), "hook", "resident", "stop"], env=admin_env, cwd=home)
    return failures


def main():
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run the standard-account proof only in public-installer-platforms CI on Windows.")
    root = Path(os.environ["RUNNER_TEMP"]) / f"ysu-{uuid.uuid4().hex[:8]}"
    try:
        with StandardUser() as user:
            create_owner_private_directory(root)
            user.grant_full_access(root)
            failures = prove(root, user)
    except Inconclusive as error:
        raise SystemExit(f"standard_user_proof_inconclusive: {error} Review the runner evidence above.")
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(f"standard_user_proof_failed_to_run: {error} Review the runner evidence above.")
    if failures:
        raise SystemExit(f"standard_user_access_failed: {', '.join(failures)}. "
                         "The per-check errors are above.")
    print("A standard account can use the administrator's install and update.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
