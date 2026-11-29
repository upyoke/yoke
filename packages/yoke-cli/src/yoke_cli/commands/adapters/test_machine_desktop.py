"""Desktop access executes on the credential-owning client after authorization."""

from __future__ import annotations

import argparse
import json
import sys

from yoke_cli.commands._helpers import (
    add_session_arg,
    ensure_handlers_loaded,
    parse_or_usage_error,
)
from yoke_cli.transport.dispatcher import build_actor, call_dispatcher
from yoke_cli.transport.test_machine_response_field import read_test_machine_field
from yoke_contracts.api.function_call import TargetRef

DESKTOP_ACCESS_USAGE = (
    "yoke test-machine desktop-access --test-machine "
    "TEST_MACHINE [--view] [--session-id S]"
)


def test_machine_desktop_access(args: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="yoke test-machine desktop-access",
        description=(
            "Open the registered RDP or VNC route and write the desktop password "
            "to a new owner-only file in the temporary directory. Prints address, route, user and "
            "password_file. desktop_route=direct reaches the host's own desktop listener over a "
            "private network such as the tailnet (desktop_host defaults to the registered host) and "
            "returns at once. desktop_route=ssh-forward is the fallback for hosts outside such a "
            "network: it holds an ssh -N -L forward on 127.0.0.1 while the command runs; press "
            "Enter or Ctrl-C (or send SIGTERM) to close it. "
            "Linux and Windows WSL reuse or start XFCE at 1920x1080 or larger and report "
            "desktop_session=started/reused/restarted and the measured resolution. "
            "RDP access ends an orphaned fixture desktop older than xrdp-sesman and starts a replacement; "
            "a connected RDP client must close before that repair. "
            "Any second Linux viewer refuses linux_desktop_viewer_connected: close the open "
            "'Yoke desktop: MACHINE' viewer (or let browser authorize finish), then retry. "
            "On os=wsl, desktop_user and desktop_port name the WSL user and its xrdp port. "
            "--view opens that same XFCE display in FreeRDP's visible SDL client, feeds the fixture "
            "password on stdin, and closes any SSH forward when the viewer closes; no password file. "
            "On native Windows (os=windows), --view opens FreeRDP on the registered RDP listener "
            "(desktop_port, usually 3389) as desktop_user, splitting DOMAIN\\user into /d: and /u:, "
            "with no SSH command or XFCE. FreeRDP opens full-screen and fits the remote desktop to the operator screen. The Windows viewer requests 1920x1080 and "
            "reports desktop_session=native. Signing in as the autologon user disconnects the console; "
            "after the viewer closes the host's YokeQa-ReturnToConsole task returns it to the console, and "
            "--view checks that over SSH for up to 10 seconds; a session left disconnected refuses "
            "windows_console_not_ready naming tscon SESSION /dest:console as administrator or a lease release. "
            "On the SSH forward, SSH host-key verification is the trust boundary (/cert:ignore). "
            "A direct RDP route pins the host's self-signed certificate on first use under the Yoke "
            "home (test-machine/rdp_certificates), prints certificate_sha256 and passes FreeRDP that "
            "fingerprint; a changed certificate refuses desktop_certificate_changed naming the line to "
            "delete if the change was deliberate. "
            "On macOS it uses SDL OpenGL rendering to keep input responsive during continuous updates. "
            "It announces and retains a mode-600, password-redacted INFO client log, returned as log_path. "
            "A connected client's logged local cancellation closes successfully; client_exit_code preserves "
            "FreeRDP's status. Failures or forced-stop hangs name the retained log and recovery. "
            "Install FreeRDP only for desktop_rdp_client_missing; remote logoff names the sesman log to inspect. "
            "if startup refuses, repair the registered fixture secret or xrdp/XFCE and rerun. "
            "On a macOS test machine's VNC route, --view runs from a Mac workstation: it opens Screen "
            "Sharing at vnc://USER@HOST:PORT after measuring the signed-in Mac display over SSH, raising an undersized display to at least 1920x1080. It copies the password to the clipboard (never argv, URL or "
            "logs), and clears it after 60 seconds if it still holds the password; clipboard-history "
            "apps may keep a copy. Press Enter when done to close any SSH forward; without a "
            "terminal it closes once the clipboard clears. Prints address, user, resolution and viewer=closed. "
            "Another workstation refuses desktop_view_requires_mac_workstation: run without --view "
            "and use any VNC client. "
            "Remove the private password copy after use. "
            "Takes an unleased host or borrows your own lease, starts a stopped cloud machine "
            "before desktop work, and releases only its acquired lease in cleanup. "
            "Last release stops a cloud machine Yoke started. "
            " A session holding a live steering seat on the project can assist an actively leased "
            "desktop without taking or releasing its lease; any other session must own the lease and "
            "otherwise receives steering_seat_required. The output names the assisting operator, "
            "seat and lease; authorization is audited in the holder's session history."
        ),
    )
    parser.add_argument(
        "--test-machine",
        metavar="TEST_MACHINE",
        required=True,
        help="Test machine to open, by name.",
    )
    parser.add_argument(
        "--view",
        action="store_true",
        help=(
            "Open the desktop in a visible viewer: FreeRDP for Linux, Windows and Windows WSL, "
            "Screen Sharing for macOS."
        ),
    )
    add_session_arg(parser)
    parsed = parse_or_usage_error(parser, args, DESKTOP_ACCESS_USAGE)
    if parsed is None:
        return 2
    ensure_handlers_loaded()
    actor = build_actor(session_id=parsed.session_id)
    response = call_dispatcher(
        function_id="test_machine.desktop_access",
        target=TargetRef(kind="global"),
        payload={"test_machine": parsed.test_machine},
        actor=actor,
    )
    if not response.success:
        error = response.error
        print(f"error: {error.code}: {error.message}", file=sys.stderr)
        if error.recovery_hint:
            print(f"recovery: {error.recovery_hint}", file=sys.stderr)
        return 1
    from yoke_contracts.machine_config.capability_secret_store import (
        MachineCapabilitySecretError,
    )
    from yoke_harness.desktop_access import DesktopAccessError, open_desktop_access

    try:
        route = dict(response.result)
        operator_access = route.pop("operator_access", None)
        if operator_access:
            print(
                f"Desktop access authorized for {operator_access['actor_name']} "
                f"(actor {operator_access['actor_id']}) alongside lease "
                f"{operator_access['lease_id']}; lease unchanged.",
                file=sys.stderr,
            )
            if operator_access.get("audit_recovery"):
                print(operator_access["audit_recovery"], file=sys.stderr)
        from yoke_cli.commands.test_machine_desktop_lease import desktop_lease

        def announce(result):
            if operator_access:
                result["operator_access"] = operator_access
            print(json.dumps(result), flush=True)

        with desktop_lease(
            project=route["project"],
            test_machine=read_test_machine_field(
                route, function_id="test_machine.desktop_access"
            ),
            settings=route["settings"],
            actor=actor,
            reason="desktop access",
            operator_access=operator_access,
        ):
            open_desktop_access(
                project=route["project"],
                test_machine=read_test_machine_field(
                    route, function_id="test_machine.desktop_access"
                ),
                settings=route["settings"],
                announce=announce,
                view=parsed.view,
            )
    except (DesktopAccessError, MachineCapabilitySecretError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


USAGE_BY_FUNCTION_ID = {"test_machine.desktop_access": DESKTOP_ACCESS_USAGE}
