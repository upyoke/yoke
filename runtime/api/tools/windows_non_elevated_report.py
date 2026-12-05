"""Home setup, evidence and per-check verdicts for the Windows non-elevated access proof."""

import json
import os
from pathlib import Path
import shutil
import subprocess

from runtime.api.tools.prove_public_installer import status_problem


TOOLS = Path(__file__).parent
CHECK_SCRIPT = TOOLS / "windows_non_elevated_checks.ps1"
CAPTURE_SCRIPT = TOOLS / "windows_captured_run.ps1"
SYSTEM_VARIABLES = (
    "SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS", "PROCESSOR_ARCHITECTURE",
    "NUMBER_OF_PROCESSORS", "ProgramData", "ProgramFiles", "ProgramFiles(x86)", "CommonProgramFiles",
)
READ_CHECKS = ("control file", "yoke.cmd shim", "current pointer", "launcher pointer", "releases folder",
               "release folder", "release lease")
WRITE_CHECK = "release folder write"
SYSTEM = Path(os.environ.get("SystemRoot", r"C:\Windows"))
# CreateProcessWithLogonW and CreateProcessWithTokenW do not search PATH for the program.
POWERSHELL = SYSTEM / "System32/WindowsPowerShell/v1.0/powershell.exe"


class Inconclusive(RuntimeError):
    pass


class Home:
    """A test home the account fully controls, as a profile would, inside the admin-private root."""

    def __init__(self, root, name, account, uv):
        self.path = root / name
        self.path.mkdir()
        account.grant_full_access(self.path)
        variables = {
            "HOME": self.path, "USERPROFILE": self.path, "APPDATA": self.path / "AppData/Roaming",
            "LOCALAPPDATA": self.path / "AppData/Local", "TEMP": self.path / "tmp", "TMP": self.path / "tmp",
            "YOKE_MACHINE_HOME": self.path / ".yoke", "UV_TOOL_DIR": self.path / "tools",
            "UV_TOOL_BIN_DIR": self.path / "bin", "UV_PYTHON_INSTALL_DIR": self.path / "python",
            "UV_PYTHON_BIN_DIR": self.path / "python-bin", "UV_CACHE_DIR": self.path / "uv-cache",
        }
        self.variables = {key: str(value) for key, value in variables.items()}
        for key in ("APPDATA", "LOCALAPPDATA", "TEMP"):
            Path(self.variables[key]).mkdir(parents=True)
        (self.path / "control").write_text("control", encoding="utf-8")
        for script in (CHECK_SCRIPT, CAPTURE_SCRIPT):
            shutil.copyfile(script, self.path / script.name)
        # Give the account uv alone, not the checkout's virtual environment that holds it.
        uv_bin = self.path / "uv-bin"
        uv_bin.mkdir()
        shutil.copy2(uv, uv_bin / "uv.exe")
        self.bindir = self.path / "bin"
        self.yoke = self.bindir / "yoke.cmd"
        search = [self.bindir, uv_bin, SYSTEM / "System32", SYSTEM, POWERSHELL.parent, SYSTEM / "System32/Wbem"]
        self.account_env = {key: os.environ[key] for key in SYSTEM_VARIABLES if key in os.environ}
        self.account_env.update(self.variables, PATH=os.pathsep.join(str(path) for path in search))

    @property
    def releases(self):
        return self.path / "tools/yoke-cli-releases/releases"

    def generation(self, version):
        matches = [path for path in self.releases.iterdir() if path.is_dir() and path.name.startswith(f"{version}-")]
        if len(matches) != 1:
            raise Inconclusive(f"Expected one release folder for {version} in {self.path}, found {len(matches)}.")
        return matches[0]


def security_descriptor(path):
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", "(Get-Acl -LiteralPath $env:YOKE_ACL_PATH).Sddl"],
        env={**os.environ, "YOKE_ACL_PATH": str(path)},
        stdout=subprocess.PIPE, text=True, check=True, timeout=30,
    )
    return result.stdout.strip()


def record_release(case, action, generation, yoke, installer_sid):
    """Print the release's evidence; return a failure when the installer's release access is missing."""
    from runtime.api.tools.windows_release_acl_check import release_access_problems

    for label, path in (("release folder", generation), ("release lease", generation / "lease")):
        print(f"{case}: {label} security descriptor: {security_descriptor(path)}", flush=True)
    for label, path in (("release pyvenv.cfg", generation / "tools/yoke-cli/pyvenv.cfg"), ("yoke.cmd", yoke)):
        text = path.read_text(encoding="utf-8").strip() if path.exists() else "missing"
        print(f"{case}: {label}:\n{text}", flush=True)
    problems = release_access_problems(generation, installer_sid)
    label = "installer release access"
    print(f"{'FAIL' if problems else 'PASS'} {case} after {action}: {label}"
          + (f": {'; '.join(problems)}" if problems else ""), flush=True)
    return [f"{case} {action}: {label}"] if problems else []


def _status_verdict(run_report):
    try:
        problem = status_problem(json.loads(run_report["stdout"]))
    except ValueError as error:
        problem = f"no status JSON ({error})"
    detail = f"exit {run_report['exit']}: {problem}; stderr: {run_report['stderr']}"
    return problem is None, detail


def _account_problem(account, *, filtered):
    if not account["medium_integrity"]:
        return "not medium integrity"
    administrators = account["administrators"]
    if filtered and "deny only" not in (administrators or ""):
        return "Administrators is not deny-only, so UAC did not filter this logon"
    if not filtered and administrators is not None:
        return "the account is in Administrators"
    return None


def check_as_account(account, home, case, action, version, generation):
    """Run the checks script as the account's non-elevated logon; return failed check names."""
    report_path = home.path / f"check-{action}.json"
    env = {
        **home.account_env,
        "YOKE_CHECK_REPORT": str(report_path), "YOKE_CHECK_CONTROL": str(home.path / "control"),
        "YOKE_CHECK_YOKE": str(home.yoke), "YOKE_CHECK_RELEASES": str(home.releases),
        "YOKE_CHECK_GENERATION": str(generation),
    }
    if not account.administrator:
        # A real second account shares the tool folder, uv cache and Python but has its own
        # profile, so it stays out of the installer's owner-private machine home (the installer's
        # settings and secrets) and the installer's other per-user folders.
        profile = home.path / "other-user-profile"
        for folder in ("AppData/Roaming", "AppData/Local", "tmp"):
            (profile / folder).mkdir(parents=True, exist_ok=True)
        env.update(
            HOME=str(profile), USERPROFILE=str(profile), APPDATA=str(profile / "AppData/Roaming"),
            LOCALAPPDATA=str(profile / "AppData/Local"), TEMP=str(profile / "tmp"), TMP=str(profile / "tmp"),
            YOKE_MACHINE_HOME=str(profile / ".yoke"),
        )
    exit_code = account.run(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(home.path / CHECK_SCRIPT.name)], env, home.path,
    )
    if not report_path.exists():
        raise Inconclusive(f"{case}: the {action} checks wrote no report (exit {exit_code:#x}).")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8-sig"))
        print(f"{case}: report after {action}: {json.dumps(report, indent=2)}", flush=True)
        problem = _account_problem(report["account"], filtered=account.administrator)
        if problem:
            raise Inconclusive(f"{case}: the checks did not run as intended: {problem}: {report['account']}")
        verdicts = [(label, report[label]["result"] == "opened", report[label].get("error", ""))
                    for label in READ_CHECKS]
        if not account.administrator:  # Another user must not gain write access to the release.
            write = report[WRITE_CHECK]
            denied = write["result"] == "failed" and "UnauthorizedAccessException" in write.get("error", "")
            verdicts.append(("release folder write denied", denied,
                             f"{write['result']} in {write['path']}: {write.get('error', '')}"))
        version_run = report["yoke --version"]
        verdicts.append(("yoke --version",
                         version_run["exit"] == 0 and version_run["stdout"].strip() == version,
                         f"exit {version_run['exit']}: {version_run['stdout']}; stderr: {version_run['stderr']}"))
        verdicts.append(("yoke status --json", *_status_verdict(report["yoke status --json"])))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise Inconclusive(f"{case}: the {action} report is unreadable: {error!r}") from error
    for label, passed, detail in verdicts:
        print(f"{'PASS' if passed else 'FAIL'} {case} after {action}: {label}" + ("" if passed else f": {detail}"),
              flush=True)
    return [f"{case} {action}: {label}" for label, passed, _ in verdicts if not passed]
