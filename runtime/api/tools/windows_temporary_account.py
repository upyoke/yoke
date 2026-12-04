"""Temporary local Windows accounts for CI-only access proofs.

A plain account (USER_PRIV_USER) is in Users only. An administrator account is
also added to Administrators, so UAC gives its interactive logons a filtered
token while a batch logon gives the elevated one: the same person, before and
after elevation. Each random password lives in memory for the account's life
and is never printed. Interactive programs start through CreateProcessWithLogonW
and elevated ones through CreateProcessWithTokenW, the Secondary Logon routes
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
LOGON32_LOGON_BATCH = 4
LOGON32_PROVIDER_DEFAULT = 0
ERROR_LOGON_TYPE_NOT_GRANTED = 1385
ADMINISTRATORS_SID = "S-1-5-32-544"
SID_TYPE_USER = 1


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


class LocalGroupMembersInfo3(ctypes.Structure):
    _fields_ = [("domain_and_name", wintypes.LPWSTR)]


def _checked(success, operation):
    if not success:
        error = ctypes.get_last_error()
        label = " (logon right not granted)" if error == ERROR_LOGON_TYPE_NOT_GRANTED else ""
        raise OSError(f"{operation}{label}: {ctypes.WinError(error)}")


def _random_password():
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(32))
        if (any(c.islower() for c in password) and any(c.isupper() for c in password)
                and any(c.isdigit() for c in password) and any(c in PASSWORD_SYMBOLS for c in password)):
            return password


def _hidden_startup():
    return StartupInfo(cb=ctypes.sizeof(StartupInfo), flags=STARTF_USESHOWWINDOW, show_window=SW_HIDE)


def _environment_block(environment):
    entries = sorted(environment.items(), key=lambda item: item[0].upper())
    block = "".join(f"{key}={value}\0" for key, value in entries) + "\0"
    return ctypes.create_unicode_buffer(block, len(block))


class TemporaryAccount:
    """Create a temporary local account, run programs as it, then delete it."""

    def __init__(self, *, administrator=False):
        self.administrator = administrator
        self.label = "administrator account" if administrator else "standard account"
        self.name = f"{'yadm' if administrator else 'ystd'}{secrets.token_hex(4)}"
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
        self.netapi.NetLocalGroupAddMembers.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        ]
        self.netapi.NetLocalGroupAddMembers.restype = wintypes.DWORD
        self.advapi.LogonUserW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        self.advapi.CreateProcessWithTokenW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
            wintypes.LPVOID, wintypes.LPCWSTR, ctypes.POINTER(StartupInfo),
            ctypes.POINTER(ProcessInformation),
        ]
        self.advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID)]
        self.advapi.LookupAccountSidW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPVOID, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ]
        self.advapi.LookupAccountNameW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
        ]
        self.advapi.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        self.kernel.LocalFree.argtypes = [wintypes.LPVOID]
        self.kernel.LocalFree.restype = wintypes.LPVOID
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
                          f"the runner refused the temporary {self.label}.")
        print(f"Created the temporary {self.label}.", flush=True)
        if self.administrator:
            try:
                member = LocalGroupMembersInfo3(domain_and_name=self.name)
                status = self.netapi.NetLocalGroupAddMembers(
                    None, self._administrators_group(), 3, ctypes.byref(member), 1)
                if status != NERR_SUCCESS:
                    raise OSError(f"NetLocalGroupAddMembers failed with status {status}; "
                                  "the runner refused to add the temporary account to Administrators.")
            except BaseException:
                self.__exit__(None, None, None)
                raise
        return self

    def sid(self):
        """Return the account's SID string."""
        sid, size = ctypes.create_string_buffer(68), wintypes.DWORD(68)
        domain, domain_size, use = ctypes.create_unicode_buffer(256), wintypes.DWORD(256), wintypes.DWORD()
        _checked(self.advapi.LookupAccountNameW(
            None, self.name, sid, ctypes.byref(size), domain, ctypes.byref(domain_size), ctypes.byref(use),
        ), "LookupAccountNameW")
        if use.value != SID_TYPE_USER:
            raise OSError(f"LookupAccountNameW found SID type {use.value}, not a user account.")
        rendered = wintypes.LPWSTR()
        _checked(self.advapi.ConvertSidToStringSidW(sid, ctypes.byref(rendered)), "ConvertSidToStringSidW")
        try:
            return rendered.value
        finally:
            self.kernel.LocalFree(rendered)

    def _administrators_group(self):
        """Return the local name of the Administrators group, whatever the display language."""
        sid = wintypes.LPVOID()
        _checked(self.advapi.ConvertStringSidToSidW(ADMINISTRATORS_SID, ctypes.byref(sid)),
                 "ConvertStringSidToSidW")
        try:
            name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            name_size, domain_size, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
            _checked(self.advapi.LookupAccountSidW(
                None, sid, name, ctypes.byref(name_size), domain, ctypes.byref(domain_size), ctypes.byref(use),
            ), "LookupAccountSidW(Administrators)")
            return name.value
        finally:
            self.kernel.LocalFree(sid)

    def __exit__(self, *exc_info):
        status = self.netapi.NetUserDel(None, self.name)
        if status == NERR_SUCCESS:
            print(f"Deleted the temporary {self.label}.", flush=True)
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
        """Run argv under an interactive logon of the account and return its exit code.

        UAC filters this logon's token when the account is an administrator.
        """
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        startup, process = _hidden_startup(), ProcessInformation()
        block = _environment_block(environment)
        _checked(self.advapi.CreateProcessWithLogonW(
            self.name, ".", self._password, LOGON_WITH_PROFILE, argv[0], command_line,
            CREATE_NEW_CONSOLE | CREATE_UNICODE_ENVIRONMENT, block, str(cwd),
            ctypes.byref(startup), ctypes.byref(process),
        ), "CreateProcessWithLogonW")
        return self._wait(process, timeout_seconds)

    def run_elevated(self, argv, environment, cwd, timeout_seconds=1200):
        """Run argv under a batch logon, which UAC does not filter, and return its exit code."""
        token = wintypes.HANDLE()
        _checked(self.advapi.LogonUserW(
            self.name, ".", self._password, LOGON32_LOGON_BATCH, LOGON32_PROVIDER_DEFAULT,
            ctypes.byref(token),
        ), "LogonUserW(batch)")
        try:
            command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            startup, process = _hidden_startup(), ProcessInformation()
            block = _environment_block(environment)
            _checked(self.advapi.CreateProcessWithTokenW(
                token, LOGON_WITH_PROFILE, argv[0], command_line,
                CREATE_NEW_CONSOLE | CREATE_UNICODE_ENVIRONMENT, block, str(cwd),
                ctypes.byref(startup), ctypes.byref(process),
            ), "CreateProcessWithTokenW")
        finally:
            self.kernel.CloseHandle(token)
        return self._wait(process, timeout_seconds)

    def _wait(self, process, timeout_seconds):
        try:
            started = time.monotonic()
            wait_result = self.kernel.WaitForSingleObject(process.process, timeout_seconds * 1000)
            if wait_result == WAIT_TIMEOUT:
                _checked(self.kernel.TerminateProcess(process.process, 1), "TerminateProcess")
                self.kernel.WaitForSingleObject(process.process, 5_000)
                raise TimeoutError(f"The {self.label}'s program did not exit within {timeout_seconds} seconds.")
            _checked(wait_result == WAIT_OBJECT_0, "WaitForSingleObject")
            exit_code = wintypes.DWORD()
            _checked(self.kernel.GetExitCodeProcess(process.process, ctypes.byref(exit_code)),
                     "GetExitCodeProcess")
            print(f"The {self.label}'s program exited {exit_code.value:#010x} "
                  f"after {time.monotonic() - started:.1f}s", flush=True)
            return exit_code.value
        finally:
            self.kernel.CloseHandle(process.thread)
            self.kernel.CloseHandle(process.process)
