"""Stream one Test Machine file to a local path over a host's SSH connection.

Each host adapter supplies the argv of a reader script for its own shell. The
script checks the target, then writes the file as base64 on stdout. Base64
keeps the bytes intact through every transport, including Windows OpenSSH and
PowerShell into WSL. This module decodes the stream in fixed-size chunks
straight into the destination, so no file is ever held whole in memory.

A reader script refuses with one of the exit codes below. Each code maps to a
named refusal with its recovery.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable, Sequence

from yoke_contracts.machine_qa_failures import bounded_machine_qa_diagnostic
from yoke_contracts.refusal_recovery import compose_refusal

COPY_TIMEOUT_SECONDS = 600
_CHUNK_BYTES = 64 * 1024
_REPORT_BYTES = 256 * 1024
_BASE64_WHITESPACE = b" \t\r\n"

NOT_ABSOLUTE_EXIT = 64
NOT_REGULAR_EXIT = 65
MISSING_EXIT = 66
TOO_LARGE_EXIT = 67
REFUSED_ROOT_EXIT = 68
UNREADABLE_EXIT = 69
LINKED_EXIT = 70
LOCKED_EXIT = 71

# Reader scripts take TARGET, MAX_BYTES and REFUSED_ROOT as $1, $2 and $3.
# Both resolve symlinks and refuse anything under the refused root before any
# other check, so no link reaches into that directory and no refusal reveals
# which names exist there.
ZSH_READER = (
    'target="$1"; max="$2"; [[ "$target" == /* ]] || exit 64; '
    'resolved="${target:A}"; root="${3:A}"; '
    '[[ "$resolved" == "$root" || "$resolved" == "$root"/* ]] && exit 68; '
    '[[ -e "$resolved" ]] || exit 66; '
    '[[ -f "$resolved" ]] || exit 65; [[ -r "$resolved" ]] || exit 69; '
    'size=$(/usr/bin/wc -c < "$resolved") || exit 69; '
    "(( size <= max )) || exit 67; "
    'exec /usr/bin/base64 < "$resolved"'
)
BASH_READER = (
    'target="$1"; max="$2"; [[ "$target" == /* ]] || exit 64; '
    'resolved=$(realpath -m -- "$target") || exit 66; '
    'root=$(realpath -m -- "$3") || exit 69; '
    '[[ "$resolved" == "$root" || "$resolved" == "$root"/* ]] && exit 68; '
    '[[ -e "$resolved" ]] || exit 66; '
    '[[ -f "$resolved" ]] || exit 65; [[ -r "$resolved" ]] || exit 69; '
    'size=$(wc -c < "$resolved") || exit 69; '
    "(( size <= max )) || exit 67; "
    'exec base64 < "$resolved"'
)


class HostCopyRefused(RuntimeError):
    """A copy that wrote nothing, with its named reason and recovery."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


def refusal(code: str, reason: str, recovery: str) -> HostCopyRefused:
    """A named HostCopyRefused whose message carries its recovery."""
    return HostCopyRefused(code, compose_refusal(reason, recovery=recovery))


def too_large(path: str, max_bytes: int) -> HostCopyRefused:
    return refusal(
        "host_copy_file_too_large",
        f"{path} is larger than the {max_bytes}-byte QA artifact limit",
        "Copy a smaller file: crop or compress it on the Test Machine with "
        "host-command, then copy the result",
    )


def exit_refusal(
    returncode: int, path: str, max_bytes: int, refused_root: str, stderr: str
) -> HostCopyRefused:
    """Name the refusal a reader script's exit code stands for."""
    if returncode == NOT_ABSOLUTE_EXIT:
        return refusal(
            "host_copy_path_not_absolute",
            f"--from {path!r} is not an absolute Test Machine path",
            "Pass the file's absolute path on the Test Machine",
        )
    if returncode == MISSING_EXIT:
        return refusal(
            "host_copy_file_missing",
            f"{path} does not exist on the Test Machine",
            "List the directory with host-command -- /bin/ls -la DIR and pass "
            "the file's exact path",
        )
    if returncode == NOT_REGULAR_EXIT:
        return refusal(
            "host_copy_not_a_file",
            f"{path} is not a regular file on the Test Machine",
            "Copy one file at a time; archive a directory with host-command "
            "first, then copy the archive",
        )
    if returncode == TOO_LARGE_EXIT:
        return too_large(path, max_bytes)
    if returncode == REFUSED_ROOT_EXIT:
        return refusal(
            "host_copy_path_in_mission_scratch",
            f"{path} is inside {refused_root}, which holds staged secrets",
            "Copy evidence from outside the mission scratch directory; never "
            "attach staged secret files",
        )
    if returncode == UNREADABLE_EXIT:
        return refusal(
            "host_copy_file_unreadable",
            f"the Test Machine user cannot read {path}",
            "Make the file readable with host-command, or copy a readable copy of it",
        )
    if returncode == LINKED_EXIT:
        return refusal(
            "host_copy_path_has_link",
            f"{path} reaches its file through a link, junction or second name "
            "on the Test Machine",
            "Copy the link's real target path, or copy the file to a plain "
            "folder with host-command first, then copy that file",
        )
    if returncode == LOCKED_EXIT:
        return refusal(
            "host_copy_file_locked",
            f"another process holds {path} open and refuses readers",
            "Close the program that holds the file, or copy it to a temporary "
            "folder with host-command first, then copy that file",
        )
    detail = f" ({stderr})" if stderr else ""
    return refusal(
        "host_copy_transfer_failed",
        f"the copy of {path} stopped with exit {returncode}{detail}",
        "Check the host with `yoke test-machine verify`, then retry the copy",
    )


def _decode_into(stream, sink, *, path: str, max_bytes: int, received=None) -> int:
    pending = b""
    written = 0
    while chunk := stream.read(_CHUNK_BYTES):
        pending += chunk.translate(None, _BASE64_WHITESPACE)
        usable = len(pending) - len(pending) % 4
        decoded = base64.b64decode(pending[:usable], validate=True)
        pending = pending[usable:]
        written += len(decoded)
        if received is not None:
            received[0] = written
        if written > max_bytes:
            raise too_large(path, max_bytes)
        sink.write(decoded)
    if pending:
        raise binascii.Error("truncated base64 stream")
    return written


def _send(process, payload: bytes | None, *, last: bool = False) -> str | None:
    """Write ``payload`` to the reader; ``last`` then closes its stdin.

    Stdin closes once the reader has its last input: portable OpenSSH (macOS,
    Git for Windows) keeps a session open until stdin ends. Returns None, or
    the step that failed and its error, so a stage names what happened; a
    reader that already exited still reports through its exit status.
    """
    if process.stdin is None:
        return None
    step = "write"
    try:
        if payload is not None:
            process.stdin.write(payload)
            step = "flush"
            process.stdin.flush()
        if last:
            step = "close"
            process.stdin.close()
    except OSError as exc:
        return f"{step} failed ({type(exc).__name__}: {exc.strerror or exc})"
    return None


def _preflight(process, preflight: Callable[[dict], None], stage: list) -> bool:
    """Check the reader's report with ``preflight``; False without a report.

    The reader already holds all its input, so stdin closes here: some SSH
    clients end a session only once its stdin ends.
    """
    line = process.stdout.readline(_REPORT_BYTES)
    stage.append("host report read")
    try:
        report = json.loads(line.decode("utf-8"))
    except ValueError:
        return False
    if not isinstance(report, dict):
        return False
    preflight(report)
    failure = _send(process, None, last=True)
    stage.append(f"report accepted; stdin close {failure}" if failure else "report accepted")
    return True


def stream_remote_file(
    argv: Sequence[str],
    destination: Path,
    *,
    path: str,
    max_bytes: int,
    refused_root: str,
    secret_values: tuple[str, ...] = (),
    stdin_payload: bytes | None = None,
    preflight: Callable[[dict], None] | None = None,
) -> int:
    """Run a reader argv and write the decoded bytes to ``destination``.

    The bytes land in a temporary file beside the destination, which replaces
    the destination only after the whole file arrived. Returns the byte count.

    ``stdin_payload`` is the reader's whole input, written before anything
    is read back. With ``preflight``, the reader's first stdout line is a
    JSON report on the file it opened and checked, followed by that file's
    stream; ``preflight`` refuses the report by raising, and no byte of the
    stream is accepted before it passes.
    """
    destination = Path(destination)
    if not destination.parent.is_dir():
        raise refusal(
            "host_copy_destination_unavailable",
            f"--to {destination}: the directory {destination.parent} does not exist",
            "Create the local directory first, or pass a path in an existing one",
        )
    if destination.is_dir():
        raise refusal(
            "host_copy_destination_unavailable",
            f"--to {destination} is a directory",
            "Pass a file path, such as DIR/screenshot.png",
        )
    # Where the transfer got to, named in a timeout refusal.
    stage, received, expired = ["reader started"], [0], []
    descriptor, temporary = tempfile.mkstemp(
        dir=destination.parent, prefix=f".{destination.name}.", suffix=".partial"
    )
    try:
        with tempfile.TemporaryFile() as stderr, os.fdopen(descriptor, "wb") as sink:
            try:
                process = subprocess.Popen(
                    list(argv),
                    stdin=subprocess.DEVNULL if stdin_payload is None else subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=stderr,
                )
            except OSError as exc:
                raise refusal(
                    "host_copy_transfer_failed",
                    f"ssh could not start ({type(exc).__name__})",
                    "Install OpenSSH on this machine, then retry the copy",
                ) from exc
            def expire():
                # Name where the transfer stood when the deadline stopped it.
                expired.extend((stage[-1], received[0]))
                process.kill()

            timer = threading.Timer(COPY_TIMEOUT_SECONDS, expire)
            timer.start()
            try:
                failure = _send(process, stdin_payload, last=preflight is None)
                if stdin_payload is not None:
                    stage.append(f"reader input {failure}" if failure else "reader input sent")
                written = None
                if preflight is None or _preflight(process, preflight, stage):
                    written = _decode_into(
                        process.stdout, sink, path=path, max_bytes=max_bytes,
                        received=received,
                    )
                    stage.append("stream end")
            except binascii.Error:
                written = None
            except BaseException:
                process.kill()
                raise
            finally:
                if process.stdin is not None:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
                # The deadline covers the reader's exit, not only its stream.
                returncode = process.wait()
                timer.cancel()
            stderr.seek(0)
            diagnostic = bounded_machine_qa_diagnostic(
                stderr.read().decode("utf-8", errors="backslashreplace"),
                secret_values,
            )
        if returncode == 0 and written is not None and not expired:
            os.replace(temporary, destination)
            return written
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    # A killed process exits negative on POSIX but 1 on Windows.
    if expired or returncode < 0:
        host = f"; the host reported: {diagnostic}" if diagnostic else ""
        raise refusal(
            "host_copy_timed_out",
            f"the copy of {path} did not finish within {COPY_TIMEOUT_SECONDS}s "
            f"(the controller reached {expired[0] if expired else stage[-1]} with "
            f"{expired[1] if expired else received[0]} bytes received{host})",
            "Check the host with `yoke test-machine verify`, then retry the copy",
        )
    if returncode == 0:
        raise refusal(
            "host_copy_transfer_failed",
            f"the copy of {path} arrived as a damaged stream",
            "Retry the copy; if it fails again, check the host with "
            "`yoke test-machine verify`",
        )
    raise exit_refusal(returncode, path, max_bytes, refused_root, diagnostic)


__all__ = [
    "BASH_READER",
    "COPY_TIMEOUT_SECONDS",
    "HostCopyRefused",
    "LINKED_EXIT",
    "LOCKED_EXIT",
    "MISSING_EXIT",
    "NOT_ABSOLUTE_EXIT",
    "NOT_REGULAR_EXIT",
    "REFUSED_ROOT_EXIT",
    "TOO_LARGE_EXIT",
    "UNREADABLE_EXIT",
    "ZSH_READER",
    "exit_refusal",
    "refusal",
    "stream_remote_file",
]
