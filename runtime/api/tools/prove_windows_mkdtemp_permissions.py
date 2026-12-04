"""CI-only probe of CPython temporary directory access under Windows tokens."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid

from yoke_contracts.owner_private_path import create_owner_private_directory

from .windows_installer_proof_token import (
    ADMINISTRATORS_SID,
    DETACHED_PROCESS,
    STATUS_DLL_INIT_FAILED,
    TOKEN_ASSIGN_PRIMARY,
    TOKEN_DUPLICATE,
    TOKEN_IMPERSONATE,
    TOKEN_QUERY,
    WindowsTokens,
)


def _security_descriptor(path):
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", "(Get-Acl -LiteralPath $env:YOKE_ACL_PROBE_PATH).Sddl"],
        env={**os.environ, "YOKE_ACL_PROBE_PATH": str(path)},
        stdout=subprocess.PIPE, text=True, check=True, timeout=30,
    )
    descriptor = result.stdout.strip()
    if not descriptor.startswith("O:"):
        raise RuntimeError("Get-Acl returned no security descriptor with an owner.")
    return descriptor


def _read(path):
    try:
        with path.open("rb") as stream:
            stream.read()
    except PermissionError as error:
        return {
            "result": type(error).__name__,
            "errno": error.errno,
            "winerror": getattr(error, "winerror", None),
        }
    return {"result": "opened"}


def _startup_events(since):
    """Print loader and crash events written since the limited launch began."""
    script = (
        "Get-WinEvent -FilterHashtable @{LogName='System','Application';"
        " StartTime=[datetime]::Parse($env:YOKE_PROBE_EVENTS_SINCE).ToLocalTime()}"
        " -ErrorAction SilentlyContinue"
        " | Where-Object { $_.ProviderName -in 'Application Popup','Application Error',"
        "'Windows Error Reporting' }"
        " | Format-List TimeCreated,LogName,ProviderName,Id,Message | Out-String -Width 400"
    )
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-Command", script],
        env={**os.environ, "YOKE_PROBE_EVENTS_SINCE": since.isoformat()},
        stdout=subprocess.PIPE, text=True, timeout=60,
    )
    events = result.stdout.strip() or "none"
    print(f"Startup events (pwsh exit {result.returncode}):\n{events}", flush=True)


def _launch_control(tokens, label, token, argv, **launch):
    try:
        exit_code = tokens.run(token, argv, **launch)
        print(f"{label} exit code: {exit_code:#010x}", flush=True)
    except (OSError, TimeoutError) as error:
        print(f"{label} could not run: {error}", flush=True)


def _diagnose_startup(tokens, administrator, limited, since):
    """Record why a limited-token child may stop before it can report anything."""
    print(f"{STATUS_DLL_INIT_FAILED:#010x} is STATUS_DLL_INIT_FAILED; the limited launch "
          "used the default WindowsTokens.run flags and a NULL lpDesktop.", flush=True)
    print(f"Token session ids: administrator {tokens.session_id(administrator)}, "
          f"limited {tokens.session_id(limited)}", flush=True)
    for label, handle, mapping in tokens.window_objects():
        try:
            name = tokens.object_name(handle)
            with tokens.window_object_security(handle) as descriptor:
                print(f"{label} {name!r} security descriptor: {tokens.sddl(descriptor)}", flush=True)
                for token_label, token in (("administrator", administrator), ("limited", limited)):
                    granted = tokens.maximum_access(token, descriptor, mapping)
                    print(f"{label} maximum access for {token_label} token: {granted:#010x}", flush=True)
        except OSError as error:
            print(f"{label} diagnostics failed: {error}", flush=True)
    python_control = [sys.executable, "-c", "raise SystemExit(7)"]
    command = [os.path.join(os.environ["SystemRoot"], "System32", "cmd.exe"), "/d", "/c", "exit 7"]
    with tokens.unrestricted_copy(administrator) as unrestricted:
        _launch_control(tokens, "Unrestricted copy running Python", unrestricted, python_control)
    _launch_control(tokens, "Limited token running Python", limited, python_control)
    _launch_control(tokens, "Limited token running cmd.exe", limited, command)
    _launch_control(tokens, "Limited token running Python without a console", limited,
                    python_control, creation_flags=DETACHED_PROCESS)
    _startup_events(since)


def _limited_child(probe):
    parent = probe.parent.parent
    tokens = WindowsTokens()
    report = {}
    try:
        with tokens.current() as token:
            report["token"] = tokens.describe(token)
        report["control"] = _read(parent / "control")
        report["probe"] = _read(probe)
    except Exception as error:
        report["error"] = str(error)
        return 1
    finally:
        (parent / "limited.json").write_text(json.dumps(report), encoding="utf-8")
    return 0


def _prove(parent):
    tokens = WindowsTokens()
    access = TOKEN_QUERY | TOKEN_DUPLICATE | TOKEN_ASSIGN_PRIMARY | TOKEN_IMPERSONATE
    with tokens.current(access) as administrator:
        admin = tokens.describe(administrator)
        print(f"Python {sys.version}", flush=True)
        print(f"Administrator token: {json.dumps(admin)}", flush=True)
        if not admin["administrators_enabled"] or admin["default_owner_sid"] != ADMINISTRATORS_SID:
            raise RuntimeError("Inconclusive: Administrators must be enabled and be the default owner.")
        control = parent / "control"
        control.touch()
        probe_directory = Path(tempfile.mkdtemp(prefix="mkdtemp-", dir=parent))
        probe = probe_directory / "probe"
        probe.touch()
        for label, path in (("parent", parent), ("control", control),
                            ("mkdtemp directory", probe_directory)):
            print(f"{label} security descriptor: {_security_descriptor(path)}", flush=True)
        probe_descriptor = _security_descriptor(probe)
        print(f"probe security descriptor: {probe_descriptor}", flush=True)
        probe_owned_by_admins = probe_descriptor.startswith(("O:BA", f"O:{ADMINISTRATORS_SID}"))
        with tokens.limited(administrator) as limited:
            print(f"Created limited token: {json.dumps(tokens.describe(limited))}", flush=True)
            since = datetime.now(timezone.utc)
            exit_code = tokens.run(limited, [sys.executable, "-m", __spec__.name, "--limited", str(probe)])
            print(f"Limited process exit code: {exit_code:#010x}", flush=True)
            if exit_code:
                try:
                    _diagnose_startup(tokens, administrator, limited, since)
                except Exception as error:  # Diagnostics must never change the probe's verdict.
                    print(f"Startup diagnostics stopped early: {type(error).__name__}: {error}", flush=True)
    result = parent / "limited.json"
    if not result.exists():
        raise RuntimeError("Inconclusive: the limited process produced no token or access report.")
    report = json.loads(result.read_text(encoding="utf-8"))
    print(f"Limited process report: {json.dumps(report)}", flush=True)
    if exit_code:
        raise RuntimeError("Inconclusive: the limited process could not complete both access checks.")
    child = report["token"]
    if (
        child["user_sid"] != admin["user_sid"] or child["default_owner_sid"] != child["user_sid"]
        or child["administrators_enabled"] or not child["administrators_deny_only"]
    ):
        raise RuntimeError("Inconclusive: the limited process did not get the expected same-user token.")
    if report["control"]["result"] != "opened":
        raise RuntimeError("Inconclusive: the limited process could not open the parent control file.")
    if not probe_owned_by_admins or report["probe"]["result"] != "PermissionError":
        raise RuntimeError("The suspected behavior was not confirmed by probe ownership and access.")


def main():
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("Run the Windows temporary directory probe in public-installer-platforms CI.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limited", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.limited is not None:
        return _limited_child(args.limited)
    parent = Path(os.environ["RUNNER_TEMP"]) / f"acl-{uuid.uuid4().hex[:10]}"
    try:
        create_owner_private_directory(parent)
        try:
            _prove(parent)
        finally:
            shutil.rmtree(parent)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        raise SystemExit(f"windows_mkdtemp_probe_failed: {error} Review the runner evidence before continuing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
