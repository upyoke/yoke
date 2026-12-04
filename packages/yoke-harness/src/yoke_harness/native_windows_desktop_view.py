"""View a native Windows test machine's own RDP desktop in FreeRDP.

Windows owns its RDP listener and autologon session, so there is no SSH run,
XFCE display or geometry probe: the viewer connects to the registered
listener with a full-HD remote desktop scaled to the local screen. Signing in as
the autologon user disconnects the console; the host's
YokeQa-ReturnToConsole task returns it when the viewer closes, and --view
proves that return over SSH before it reports the viewer closed.
"""

from __future__ import annotations

from yoke_harness.desktop_geometry import MINIMUM_RESOLUTION
from yoke_harness.desktop_access import DesktopAccessError
from yoke_harness.rdp_desktop_client import DesktopView, watch_view

DISPLAY_OPTIONS = ("/f", f"/size:{MINIMUM_RESOLUTION}", f"/smart-sizing:{MINIMUM_RESOLUTION}")
SESSION = {"desktop_session": "native", "resolution": MINIMUM_RESOLUTION}


def open_native_view(project, test_machine, settings, password):
    """Start the viewer and leave it open until close()."""
    return DesktopView.start(
        project, test_machine, settings, password, list(DISPLAY_OPTIONS), dict(SESSION)
    )


def view_native_desktop(project, test_machine, settings, password):
    """Open the viewer, then report its outcome once the console is back."""
    key_path = _ssh_key(test_machine)
    try:
        outcome = watch_view(open_native_view(project, test_machine, settings, password))
    except DesktopAccessError as exc:
        console = _returned_console(settings, key_path)
        if console is None:
            raise
        raise DesktopAccessError(f"{exc}; also {console}") from None
    console = _returned_console(settings, key_path)
    if console is not None:
        raise DesktopAccessError(console)
    return {**outcome, "windows_console": "returned"}


def _ssh_key(test_machine):
    from yoke_contracts.machine_config.capability_secret_store import (
        test_machine_secret_path,
    )

    key_path = test_machine_secret_path(test_machine, "ssh_private_key")
    if not key_path.is_file():
        raise DesktopAccessError(
            "desktop_ssh_key_missing: --view checks over SSH that the console returns "
            "after the viewer closes; import the SSH key with yoke test-machine secret set "
            f"--test-machine {test_machine} --key ssh_private_key --value-file FILE"
        )
    return key_path


def _returned_console(settings, key_path):
    """Return None once the lab account is back on the console, else the refusal."""
    from yoke_contracts.machine_qa_failures import HostControlLocalError
    from yoke_harness.native_windows.console import await_console_return
    from yoke_harness.native_windows.console_status import read_task_status
    from yoke_harness.ssh_native_windows_host_operations import (
        SshNativeWindowsHostOperations,
    )

    try:
        control = SshNativeWindowsHostOperations(settings=settings, key_path=key_path)
    except HostControlLocalError as exc:
        return (
            f"{exc.code}: could not reach the host over SSH to check that the console "
            f"returned after the viewer closed: {exc.detail}; recovery: {exc.recovery_hint}"
        )
    console = await_console_return(control)
    if console.ok:
        return None
    task = read_task_status(control)
    return (
        f"{console.error_code}: the lab account did not return to the console after the "
        f"viewer closed: {console.evidence['diagnostic']}; {task.summary}; "
        f"recovery: {console.evidence['recovery']}"
    )
