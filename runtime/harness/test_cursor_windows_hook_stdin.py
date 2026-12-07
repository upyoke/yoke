"""Every Windows Cursor hook command passes Cursor's stdin payload to yoke.

Cursor runs a hook command on Windows as ``<payload> | & { $input | <command> }``
(observed in its hook log on Lab 1). A rendered command that cannot sit after
``$input |`` (for example one that starts with a PowerShell statement such
as ``if``) runs ``yoke hook evaluate`` with no payload: hooks degrade, and a
hosted relay refuses the empty payload and blocks the prompt.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from yoke_contracts.harness_machine_hooks import HARNESS_MACHINE_HOOKS
from yoke_contracts.hook_runner.config_owner import (
    CURSOR_PROJECT_CONFIG_OWNER,
    CURSOR_USER_CONFIG_OWNER,
)
from yoke_contracts.hook_shell_command import windows_hook_command

_CURSOR = HARNESS_MACHINE_HOOKS["cursor"]
_COMMANDS = sorted(
    {
        (owner, event.verb)
        for event in _CURSOR.events
        for owner in (CURSOR_USER_CONFIG_OWNER, CURSOR_PROJECT_CONFIG_OWNER)
    }
)


@pytest.mark.windows
@pytest.mark.windows_only(reason="runs rendered hooks the way Cursor runs them on Windows")
@pytest.mark.parametrize(("owner", "verb"), _COMMANDS)
def test_cursor_delivers_the_hook_payload_to_yoke(tmp_path, owner, verb) -> None:
    received = tmp_path / "received.json"
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import sys\n"
        f"open({str(received)!r}, 'w', encoding='utf-8').write(sys.stdin.read())\n",
        encoding="utf-8",
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "yoke.cmd").write_text(
        f'@"{sys.executable}" "{probe}" %*\r\n@exit /b 0\r\n', encoding="utf-8"
    )
    payload = json.dumps({"session_id": "s-1", "hook_event_name": verb})
    payload_file = tmp_path / "payload.json"
    payload_file.write_text(payload, encoding="utf-8")
    command = windows_hook_command("cursor", verb, owner)

    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"$env:PATH = '{bin_dir};' + $env:PATH; "
            f"Get-Content -Raw -LiteralPath '{payload_file}' | & {{ $input | {command} }}",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
    )

    assert result.returncode == 0, (command, result.stderr)
    assert received.exists(), (command, result.stderr)
    # Windows PowerShell pipes text to a native command with a UTF-8 byte-order
    # mark; what matters is that the payload itself arrives.
    delivered = received.read_text(encoding="utf-8-sig").strip()
    assert delivered, f"no payload reached yoke: {command}"
    assert json.loads(delivered) == json.loads(payload), command
