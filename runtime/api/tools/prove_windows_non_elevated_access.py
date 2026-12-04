"""CI-only proof: can non-elevated users run a Yoke release that an elevated install or update made?

Two cases run on the disposable Windows runner, each with its own home:
- another user: the runner's administrator installs, then updates, Yoke into
  a home that a temporary standard account controls; that account then uses it.
- the same person: a temporary account in Administrators installs, then
  updates, through an elevated batch logon; its own UAC-filtered interactive
  logon then uses it.
After each install and update the non-elevated logon reads the install and
runs Yoke. Every check reports PASS or FAIL with the exact error; any failure
fails the step. Another user must also stay unable to write into the release.
"""

import csv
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
)
from runtime.api.tools.windows_non_elevated_report import (
    CAPTURE_SCRIPT,
    POWERSHELL,
    SYSTEM,
    Home,
    Inconclusive,
    check_as_account,
    record_release,
)
from runtime.api.tools.windows_release_acl_check import current_user_sid
from runtime.api.tools.windows_temporary_account import TemporaryAccount


LAUNCH_CONTROL_EXIT = 7
HIGH_INTEGRITY_SID = "S-1-16-12288"
ADMINISTRATORS_SID = "S-1-5-32-544"
ANOTHER_USER = "another user"
SAME_PERSON = "same person"


def _launch_control(account, home):
    exit_code = account.run([str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command",
                             f"exit {LAUNCH_CONTROL_EXIT}"], home.account_env, home.path)
    if exit_code != LAUNCH_CONTROL_EXIT:
        raise Inconclusive(f"The {account.label} could not start PowerShell (exit {exit_code:#x}).")


def _elevated(account, home, env, label, argv):
    """Run argv through the account's elevated logon; return (exit code, combined output)."""
    log = home.path / f"{label}.log"
    exit_code = account.run_elevated(
        [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-File", str(home.path / CAPTURE_SCRIPT.name), *argv],
        {**env, "YOKE_CAPTURE_LOG": str(log)}, home.path,
    )
    output = log.read_text(encoding="utf-8-sig").strip() if log.exists() else ""
    print(f"{SAME_PERSON}: elevated {label} exited {exit_code}:\n{output}", flush=True)
    return exit_code, output


def _require_elevated(account, home, env):
    exit_code, output = _elevated(account, home, env, "token",
                                  [str(SYSTEM / "System32/whoami.exe"), "/groups", "/fo", "csv"])
    if exit_code:
        raise Inconclusive(f"The administrator account's elevated whoami exited {exit_code}: {output}")
    groups = {row["SID"]: row["Attributes"] for row in csv.DictReader(output.splitlines()) if "SID" in row}
    administrators = groups.get(ADMINISTRATORS_SID, "")
    if HIGH_INTEGRITY_SID not in groups or "Enabled group" not in administrators:
        raise Inconclusive("The administrator account's batch logon did not get an elevated token: "
                           f"Administrators {administrators!r}, high integrity {HIGH_INTEGRITY_SID in groups}.")


def _same_person_step(account, home, env, number, publication, version):
    if number == 0:
        shutil.copyfile(publication / "install.ps1", home.path / "install.ps1")
        argv = [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(home.path / "install.ps1"), "--no-setup"]
    else:
        argv = [str(home.yoke), "update", "--json"]
    action = ("install", "update")[number]
    exit_code, output = _elevated(account, home, env, action, argv)
    if exit_code:
        raise RuntimeError(f"installer_ci_failed: the elevated {action} exited {exit_code}: {output}")
    exit_code, output = _elevated(account, home, env, f"{action}-version", [str(home.yoke), "--version"])
    if exit_code or output.splitlines()[-1:] != [version]:
        raise Inconclusive(f"The elevated yoke --version gave {output!r} (exit {exit_code}), not {version}.")


def prove(root, other, same):
    checkout = Path(__file__).resolve().parents[3]
    source = root / "source"
    run(["git", "clone", "--shared", str(checkout), str(source)])
    uv = shutil.which("uv")
    if uv is None:
        raise Inconclusive("uv is not on PATH; the workflow's locked environment step installs it.")
    another, own = Home(root, "another-user", other, uv), Home(root, "same-person", same, uv)
    _launch_control(other, another)
    _launch_control(same, own)
    admin_env = {key: value for key, value in os.environ.items()
                 if not key.startswith(("YOKE_", "UV_", "XDG_"))}
    admin_env.update(another.variables, YOKE_INSTALL_YES="1", YOKE_NO_SETUP="1",
                     PATH=str(another.bindir) + os.pathsep + os.environ["PATH"])
    admin_sid, same_sid = current_user_sid(), same.sid()
    failures = []
    with loopback_publication(root) as (publication, origin), preserved_windows_user_path():
        admin_env["YOKE_INSTALL_BASE_URL"] = origin
        own_env = {**own.account_env, "YOKE_INSTALL_BASE_URL": origin, "YOKE_INSTALL_YES": "1",
                   "YOKE_NO_SETUP": "1"}
        _require_elevated(same, own, own_env)
        try:
            for number, action in enumerate(("install", "update")):
                build = publish_release(source, root, number, origin, publication)
                if number == 0:
                    install_with_native_installer(publication, admin_env, another.path)
                else:
                    run([str(another.yoke), "update", "--json"], env=admin_env, cwd=another.path)
                admin_version = run([str(another.yoke), "--version"], env=admin_env, cwd=another.path)
                if admin_version != build.version:
                    raise Inconclusive(f"Administrator yoke --version gave {admin_version}, not {build.version}.")
                generation = another.generation(build.version)
                failures += record_release(ANOTHER_USER, action, generation, another.yoke, admin_sid)
                failures += check_as_account(other, another, ANOTHER_USER, action, build.version, generation)
                _same_person_step(same, own, own_env, number, publication, build.version)
                generation = own.generation(build.version)
                failures += record_release(SAME_PERSON, action, generation, own.yoke, same_sid)
                failures += check_as_account(same, own, SAME_PERSON, action, build.version, generation)
        finally:
            if another.yoke.exists():
                run([str(another.yoke), "hook", "resident", "stop"], env=admin_env, cwd=another.path)
            if own.yoke.exists():
                _elevated(same, own, own_env, "resident-stop", [str(own.yoke), "hook", "resident", "stop"])
    return failures


def main():
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run the non-elevated access proof only in public-installer-platforms CI on Windows.")
    root = Path(os.environ["RUNNER_TEMP"]) / f"yne-{uuid.uuid4().hex[:8]}"
    try:
        with TemporaryAccount() as other, TemporaryAccount(administrator=True) as same:
            create_owner_private_directory(root)
            failures = prove(root, other, same)
    except Inconclusive as error:
        raise SystemExit(f"non_elevated_proof_inconclusive: {error} Review the runner evidence above.")
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(f"non_elevated_proof_failed_to_run: {error} Review the runner evidence above.")
    if failures:
        raise SystemExit(f"non_elevated_access_failed: {', '.join(failures)}. The per-check errors are above.")
    print("Another user and the same person's filtered logon can both use the elevated install and update.",
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
