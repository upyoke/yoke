"""The shared stdin reader refuses a source that never ends and reads the rest.

Each case runs a real child process with a real fd 0, because the refusal
reads the descriptor itself: a terminal, the harness's stdio socket, a
socketpair from ssh, a pipe, a heredoc or a file.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from yoke_contracts.harness_family_identity import AMBIENT_ENV_VARS

_POSIX_ONLY = pytest.mark.posix_only("sockets, ptys and /bin/sh heredocs are POSIX descriptors")

# The incident's reader, unchanged: `yoke say --stdin` reads through it.
_SAY_READER = (
    "import argparse, sys\n"
    "from yoke_cli.commands.adapters.session_control_common import read_stdin_payload\n"
    "{patch}"
    "try:\n"
    "    body = read_stdin_payload(argparse.Namespace(stdin=True))\n"
    "except ValueError as exc:\n"
    "    print(exc, file=sys.stderr); sys.exit(3)\n"
    "sys.stdout.buffer.write((body or '').encode('utf-8'))\n"
)
_NO_HARNESS_ANCESTOR = (
    "import yoke_contracts.harness_family_identity as identity\n"
    "identity.nearest_harness_family = lambda *a, **k: None\n"
)
_BODY = "line `yoke say --stdin` and $(whoami)\nünïcödé\ttab\n\n"


def _env(*, session: bool) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in AMBIENT_ENV_VARS}
    env["YOKE_SESSION_ID"] = "operator-override-is-not-a-harness"
    if session:
        env["CLAUDE_CODE_SESSION_ID"] = "session-under-test"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(stdin, *, session: bool, outside_harness: bool = False, timeout: float = 20):
    code = _SAY_READER.format(patch=_NO_HARNESS_ANCESTOR if outside_harness else "")
    return subprocess.run(
        [sys.executable, "-c", code],
        stdin=stdin,
        capture_output=True,
        env=_env(session=session),
        timeout=timeout,
    )


@_POSIX_ONLY
def test_open_silent_harness_socket_refuses_at_once():
    child_end, harness_end = socket.socketpair()
    try:
        started = time.monotonic()
        result = _run(child_end.fileno(), session=True)
        elapsed = time.monotonic() - started
    finally:
        child_end.close()
        harness_end.close()

    assert result.returncode == 3
    stderr = result.stderr.decode()
    assert "stdin_is_harness_stream" in stderr
    assert "printf" in stderr and "< note.txt" in stderr
    assert elapsed < 15


@_POSIX_ONLY
def test_terminal_with_no_input_refuses_at_once():
    import pty

    primary, secondary = pty.openpty()
    try:
        result = _run(secondary, session=False)
    finally:
        os.close(primary)
        os.close(secondary)

    assert result.returncode == 3
    assert "stdin_is_terminal" in result.stderr.decode()


@_POSIX_ONLY
def test_socketpair_with_no_harness_variables_or_ancestor_delivers():
    # ssh -F none sends no harness variables, so a remote yoke sees neither.
    child_end, sender = socket.socketpair()
    try:
        writer = threading.Thread(
            target=lambda: (sender.sendall(_BODY.encode()), sender.shutdown(socket.SHUT_WR))
        )
        writer.start()
        result = _run(child_end.fileno(), session=False, outside_harness=True)
        writer.join()
    finally:
        child_end.close()
        sender.close()

    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout.decode() == _BODY


@pytest.mark.windows
def test_producer_whose_first_byte_is_late_still_delivers():
    child = subprocess.Popen(
        [sys.executable, "-c", _SAY_READER.format(patch="")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_env(session=True),
    )
    time.sleep(31)
    stdout, stderr = child.communicate(_BODY.encode(), timeout=30)

    assert child.returncode == 0, stderr.decode()
    assert stdout.decode() == _BODY


@pytest.mark.windows
def test_pipe_delivers_byte_for_byte():
    result = subprocess.run(
        [sys.executable, "-c", _SAY_READER.format(patch="")],
        input=_BODY.encode(),
        capture_output=True,
        env=_env(session=True),
        timeout=20,
    )

    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout.decode() == _BODY


@pytest.mark.windows
def test_redirected_file_delivers_byte_for_byte(tmp_path: Path):
    note = tmp_path / "note.txt"
    note.write_bytes(_BODY.encode())
    with note.open("rb") as handle:
        result = _run(handle, session=True)

    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout.decode() == _BODY


@_POSIX_ONLY
def test_quoted_heredoc_delivers_byte_for_byte(tmp_path: Path):
    script = tmp_path / "reader.py"
    script.write_text(_SAY_READER.format(patch=""), encoding="utf-8")
    command = f"{sys.executable} {script} <<'E'\n{_BODY}E\n"
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=_env(session=True),
        timeout=20,
    )

    assert result.returncode == 0, result.stderr.decode()
    assert result.stdout.decode() == _BODY


@_POSIX_ONLY
def test_yoke_say_on_the_harness_socket_prints_a_named_refusal():
    child_end, harness_end = socket.socketpair()
    try:
        result = subprocess.run(
            [sys.executable, "-m", "yoke_cli.main", "say", "--session", "S", "--stdin"],
            stdin=child_end.fileno(),
            capture_output=True,
            env=_env(session=True),
            timeout=30,
        )
    finally:
        child_end.close()
        harness_end.close()

    stderr = result.stderr.decode()
    assert result.returncode == 2
    assert "stdin_is_harness_stream" in stderr
    assert "Traceback" not in stderr
