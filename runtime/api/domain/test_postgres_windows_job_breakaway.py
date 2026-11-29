"""The embedded server outlives the Windows job of the command that started it.

Windows OpenSSH runs each command in a kill-on-close job and ends it when the
session closes; a postmaster left in that job died with the command. Real
Win32 jobs stand in for the SSH session here.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil
import pytest

from yoke_core.domain import postgres_cluster_process

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(os.name != "nt", reason="needs real Win32 jobs"),
]

KILL_ON_JOB_CLOSE = 0x2000
BREAKAWAY_OK = 0x800


def _job(flags: int):
    from yoke_contracts.platform_process_windows import Job

    class Basic(ctypes.Structure):
        _fields_ = [("user_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("min_set", ctypes.c_size_t),
                    ("max_set", ctypes.c_size_t), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6)]
        _fields_ += [(name, ctypes.c_size_t) for name in (
            "process_memory", "job_memory", "peak_process", "peak_job")]

    job = Job()
    limits = Extended()
    limits.basic.flags = flags
    apply = job.api.SetInformationJobObject
    apply.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    apply.restype = wintypes.BOOL
    assert apply(job.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    return job


def _start_in_job(tmp_path: Path, flags: int, *, server: bool):
    """Run a pg_ctl stand-in inside a job; it leaves a server-like grandchild."""
    go, pid_file = tmp_path / "go", tmp_path / "server.pid"
    server_code = "import time; time.sleep(60)"
    pg_ctl = (
        "import pathlib,subprocess,sys; "
        f"p=subprocess.Popen([sys.executable,'-c',{server_code!r}]); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid))"
    )
    helper = (
        "import pathlib,sys,time\n"
        f"while not pathlib.Path({str(go)!r}).exists(): time.sleep(.02)\n"
        "from yoke_core.domain import postgres_cluster_process as p\n"
        f"r=p._run([sys.executable,'-c',{pg_ctl!r}], server={server!r}, timeout=30)\n"
        "print(r.returncode, r.stderr)\n"
    )
    job = _job(flags)
    process = subprocess.Popen([sys.executable, "-c", helper], stdout=subprocess.PIPE, text=True)
    job.assign(process)
    go.touch()
    output, _ = process.communicate(timeout=60)
    return job, output, pid_file


@pytest.mark.parametrize("server", [True, False])
def test_server_start_survives_the_callers_job_closing(tmp_path, server):
    job, output, pid_file = _start_in_job(tmp_path, KILL_ON_JOB_CLOSE | BREAKAWAY_OK, server=server)
    assert output.startswith("0 "), output
    pid = int(pid_file.read_text())
    job.close()
    try:
        deadline = time.monotonic() + 5
        while psutil.pid_exists(pid) and not server and time.monotonic() < deadline:
            time.sleep(0.05)
        assert psutil.pid_exists(pid) is server
    finally:
        if psutil.pid_exists(pid):
            psutil.Process(pid).kill()


def test_job_that_forbids_breakaway_refuses_by_name(tmp_path):
    job, output, pid_file = _start_in_job(tmp_path, KILL_ON_JOB_CLOSE, server=True)
    job.close()
    assert output.startswith("1 "), output
    assert "postgres_job_breakaway_denied" in output
    assert not pid_file.exists()
