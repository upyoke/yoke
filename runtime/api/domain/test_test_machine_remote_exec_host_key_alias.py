"""`yoke test-machine exec` keeps a cloud HostKeyAlias out of ssh's own lines.

A cloud Test Machine pins its host key under its resource id, which on Azure
carries the subscription id. OpenSSH names that alias in its first-connection
"Permanently added" warning; the transcript must not.
"""

from __future__ import annotations

import subprocess
import sys

import pytest

from yoke_harness.test_machine_remote_exec import (
    RemoteExecRefusal,
    known_hosts_path,
    run_remote_command,
)

INSTANCE = "/subscriptions/sub-0001/resourceGroups/Lab/providers/Microsoft.Compute/virtualMachines/VM"
# OpenSSH lowercases HostKeyAlias before it prints the warning.
WARNING = f"Warning: Permanently added '{INSTANCE.lower()}' (ED25519) to the list of known hosts.\n"
KEEPALIVE = "Timeout, server lab.example.ts.net not responding.\n"


def _ssh(stdout: str, stderr: str, returncode: int, calls: list[list[str]]):
    """A fake ssh that writes its stderr one byte at a time."""

    def popen(argv: list[str], **kwargs) -> subprocess.Popen:
        calls.append(argv)
        script = (
            "import sys\n"
            f"for c in {stderr!r}: sys.stderr.write(c); sys.stderr.flush()\n"
            # Raw bytes: Windows text mode would turn \n into \r\n.
            f"sys.stdout.buffer.write({stdout.encode()!r}); sys.exit({returncode})"
        )
        return subprocess.Popen([sys.executable, "-c", script], **kwargs)

    return popen


def _run(tmp_path, popen):
    return run_remote_command(
        host="lab.example.ts.net",
        user="qa",
        command=["true"],
        yoke_home=tmp_path,
        environ={"SSH_AUTH_SOCK": "/tmp/agent.sock"},
        popen=popen,
        cloud_instance_id=INSTANCE,
    )


def test_first_connection_warning_does_not_print_the_alias(tmp_path, capsys):
    calls: list[list[str]] = []
    completed = _run(
        tmp_path, _ssh(f"{INSTANCE}\n", WARNING + f"remote {INSTANCE} error\n", 0, calls)
    )
    out, err = capsys.readouterr()
    assert f"HostKeyAlias={INSTANCE}" in calls[0]
    for text in (err, completed.stderr):
        assert "/subscriptions/" not in text.lower()
    assert "Permanently added '[REDACTED]' (ED25519)" in err
    assert "remote [REDACTED] error" in err
    # Remote stdout is the command's own answer and stays byte-faithful.
    assert out == completed.stdout == f"{INSTANCE}\n"


def test_keepalive_timeout_stays_visible_and_recovery_stays_runnable(tmp_path, capsys):
    with pytest.raises(RemoteExecRefusal) as refusal:
        _run(tmp_path, _ssh("", WARNING + KEEPALIVE, 255, []))
    _, err = capsys.readouterr()
    assert KEEPALIVE.strip() in err and "/subscriptions/" not in err
    assert KEEPALIVE.strip() in str(refusal.value)
    assert "/subscriptions/" not in str(refusal.value)
    assert (
        f"ssh-keygen -R {INSTANCE} -f {known_hosts_path(tmp_path)}"
        in refusal.value.recovery
    )
