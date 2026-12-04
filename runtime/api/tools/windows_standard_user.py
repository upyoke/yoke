"""Temporary standard Windows account for CI-only access proofs.

The account is a plain local user (USER_PRIV_USER), so Windows places it in
the Users group only. Its random password lives in memory for the account's
life and is never printed. Programs run under a normal interactive logon
through CreateProcessWithLogonW, the documented Secondary Logon route that
runas uses.
"""

import ctypes
from ctypes import wintypes
import secrets
import string
import subprocess
import time


USER_PRIV_USER = 1
UF_SCRIPT = 0x0001
UF_DONT_EXPIRE_PASSWD = 0x10000
NERR_SUCCESS = 0
LOGON_WITH_PROFILE = 0x00000001
CREATE_NEW_CONSOLE = 0x00000010
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
PASSWORD_SYMBOLS = "!#%*+-=?@^_"


class UserInfo1(ctypes.Structure):
    _fields_ = [
        ("name", wintypes.LPWSTR),
        ("password", wintypes.LPWSTR),
        ("password_age", wintypes.DWORD),
        ("privilege", wintypes.DWORD),
        ("home_dir", wintypes.LPWSTR),
        ("comment", wintypes.LPWSTR),
        ("flags", wintypes.DWORD),
        ("script_path", wintypes.LPWSTR),
    ]


class StartupInfo(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("reserved", wintypes.LPWSTR),
        ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR),
        ("x", wintypes.DWORD),
        ("y", wintypes.DWORD),
        ("x_size", wintypes.DWORD),
        ("y_size", wintypes.DWORD),
        ("x_chars", wintypes.DWORD),
        ("y_chars", wintypes.DWORD),
        ("fill_attribute", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("show_window", wintypes.WORD),
        ("reserved_size", wintypes.WORD),
        ("reserved_bytes", wintypes.LPVOID),
        ("stdin", wintypes.HANDLE),
        ("stdout", wintypes.HANDLE),
        ("stderr", wintypes.HANDLE),
    ]


class ProcessInformation(ctypes.Structure):
    _fields_ = [
        ("process", wintypes.HANDLE),
        ("thread", wintypes.HANDLE),
        ("process_id", wintypes.DWORD),
        ("thread_id", wintypes.DWORD),
    ]


def _checked(success, operation):
    if not success:
        raise OSError(f"{operation}: {ctypes.WinError(ctypes.get_last_error())}")


def _random_password():
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(32))
        if (any(c.islower() for c in password) and any(c.isupper() for c in password)
                and any(c.isdigit() for c in password) and any(c in PASSWORD_SYMBOLS for c in password)):
            return password


def _environment_block(environment):
    entries = sorted(environment.items(), key=lambda item: item[0].upper())
    block = "".join(f"{key}={value}\0" for key, value in entries) + "\0"
    return ctypes.create_unicode_buffer(block, len(block))


class StandardUser:
    """Create a temporary standard account, run programs as it, then delete it."""

    def __init__(self):
        self.name = f"ystd{secrets.token_hex(4)}"
        self._password = _random_password()
        self.netapi = ctypes.WinDLL("netapi32")
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.netapi.NetUserAdd.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD),
        ]
        self.netapi.NetUserAdd.restype = wintypes.DWORD
        self.netapi.NetUserDel.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        self.netapi.NetUserDel.restype = wintypes.DWORD
        self.advapi.CreateProcessWithLogonW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, wintypes.LPVOID,
            wintypes.LPCWSTR, ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInformation),
        ]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.WaitForSingleObject.restype = wintypes.DWORD
        self.kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

    def __enter__(self):
        info = UserInfo1(
            name=self.name, password=self._password, privilege=USER_PRIV_USER,
            comment="Temporary standard account for an installer CI proof",
            flags=UF_SCRIPT | UF_DONT_EXPIRE_PASSWD,
        )
        bad_field = wintypes.DWORD()
        status = self.netapi.NetUserAdd(None, 1, ctypes.byref(info), ctypes.byref(bad_field))
        if status != NERR_SUCCESS:
            raise OSError(f"NetUserAdd failed with status {status} (field {bad_field.value}); "
                          "the runner refused the temporary standard account.")
        print("Created the temporary standard account.", flush=True)
        return self

    def __exit__(self, *exc_info):
        status = self.netapi.NetUserDel(None, self.name)
        if status == NERR_SUCCESS:
            print("Deleted the temporary standard account.", flush=True)
        else:
            print(f"NetUserDel failed with status {status}; the disposable runner keeps the account.",
                  flush=True)
        return False

    def grant_full_access(self, directory):
        """Give the account inheritable full control of a test folder it uses as home."""
        subprocess.run(
            ["icacls", str(directory), "/grant", f"{self.name}:(OI)(CI)F"],
            stdout=subprocess.DEVNULL, check=True, timeout=60,
        )

    def run(self, argv, environment, cwd, timeout_seconds=600):
        """Run argv under a normal logon of the account and return its exit code."""
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        startup = StartupInfo(cb=ctypes.sizeof(StartupInfo), flags=STARTF_USESHOWWINDOW,
                              show_window=SW_HIDE)
        process = ProcessInformation()
        block = _environment_block(environment)
        _checked(self.advapi.CreateProcessWithLogonW(
            self.name, ".", self._password, LOGON_WITH_PROFILE, argv[0], command_line,
            CREATE_NEW_CONSOLE | CREATE_UNICODE_ENVIRONMENT, block, str(cwd),
            ctypes.byref(startup), ctypes.byref(process),
        ), "CreateProcessWithLogonW")
        try:
            started = time.monotonic()
            wait_result = self.kernel.WaitForSingleObject(process.process, timeout_seconds * 1000)
            if wait_result == WAIT_TIMEOUT:
                _checked(self.kernel.TerminateProcess(process.process, 1), "TerminateProcess")
                self.kernel.WaitForSingleObject(process.process, 5_000)
                raise TimeoutError(f"The standard-account program did not exit within {timeout_seconds} seconds.")
            _checked(wait_result == WAIT_OBJECT_0, "WaitForSingleObject")
            exit_code = wintypes.DWORD()
            _checked(self.kernel.GetExitCodeProcess(process.process, ctypes.byref(exit_code)),
                     "GetExitCodeProcess")
            print(f"Standard-account program exited {exit_code.value:#010x} "
                  f"after {time.monotonic() - started:.1f}s", flush=True)
            return exit_code.value
        finally:
            self.kernel.CloseHandle(process.thread)
            self.kernel.CloseHandle(process.process)
