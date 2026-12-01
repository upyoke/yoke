"""Limited-token process support for the Windows installer CI proofs."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import subprocess


ADMINISTRATORS_SID = "S-1-5-32-544"
TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_DUPLICATE = 0x0002
TOKEN_IMPERSONATE = 0x0004
TOKEN_QUERY = 0x0008
LUA_TOKEN = 0x0004
SE_GROUP_ENABLED = 0x0004
SE_GROUP_USE_FOR_DENY_ONLY = 0x0010
TOKEN_USER = 1
TOKEN_GROUPS = 2
TOKEN_OWNER = 4
TOKEN_ELEVATION_TYPE = 18
TOKEN_INTEGRITY_LEVEL = 25
ERROR_INSUFFICIENT_BUFFER = 122
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
CREATE_NO_WINDOW = 0x08000000


class SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", wintypes.LPVOID), ("attributes", wintypes.DWORD)]


class TokenGroups(ctypes.Structure):
    _fields_ = [("count", wintypes.DWORD), ("first_group", SidAndAttributes)]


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


class WindowsTokens:
    def __init__(self):
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle_out = ctypes.POINTER(wintypes.HANDLE)
        dword_out = ctypes.POINTER(wintypes.DWORD)
        self.advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, handle_out]
        self.advapi.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, dword_out,
        ]
        self.advapi.ConvertSidToStringSidW.argtypes = [
            wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR),
        ]
        self.advapi.CreateRestrictedToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID, handle_out,
        ]
        self.advapi.CreateProcessAsUserW.argtypes = [
            wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID,
            wintypes.LPVOID, wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID,
            wintypes.LPCWSTR, ctypes.POINTER(StartupInfo), ctypes.POINTER(ProcessInformation),
        ]
        self.kernel.GetCurrentProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.LocalFree.argtypes = [wintypes.HLOCAL]
        self.kernel.LocalFree.restype = wintypes.HLOCAL
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.WaitForSingleObject.restype = wintypes.DWORD
        self.kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, dword_out]
        self.kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]

    @contextmanager
    def current(self, access=TOKEN_QUERY):
        token = wintypes.HANDLE()
        _checked(self.advapi.OpenProcessToken(
            self.kernel.GetCurrentProcess(), access, ctypes.byref(token),
        ), "OpenProcessToken")
        try:
            yield token
        finally:
            self.kernel.CloseHandle(token)

    @contextmanager
    def limited(self, token):
        limited = wintypes.HANDLE()
        _checked(self.advapi.CreateRestrictedToken(
            token, LUA_TOKEN, 0, None, 0, None, 0, None, ctypes.byref(limited),
        ), "CreateRestrictedToken(LUA_TOKEN)")
        try:
            yield limited
        finally:
            self.kernel.CloseHandle(limited)

    def _information(self, token, category):
        needed = wintypes.DWORD()
        self.advapi.GetTokenInformation(token, category, None, 0, ctypes.byref(needed))
        _checked(ctypes.get_last_error() == ERROR_INSUFFICIENT_BUFFER, "GetTokenInformation size")
        data = ctypes.create_string_buffer(needed.value)
        _checked(self.advapi.GetTokenInformation(
            token, category, data, needed.value, ctypes.byref(needed),
        ), "GetTokenInformation")
        return data

    def _sid_string(self, sid):
        string = wintypes.LPWSTR()
        _checked(self.advapi.ConvertSidToStringSidW(sid, ctypes.byref(string)), "ConvertSidToStringSidW")
        try:
            return string.value
        finally:
            self.kernel.LocalFree(ctypes.cast(string, wintypes.HLOCAL))

    def _identity_sid(self, token, category):
        data = self._information(token, category)
        return self._sid_string(wintypes.LPVOID.from_buffer(data).value)

    def describe(self, token):
        data = self._information(token, TOKEN_GROUPS)
        count = TokenGroups.from_buffer(data).count
        groups = (SidAndAttributes * count).from_buffer(data, TokenGroups.first_group.offset)
        admin_attributes = next(
            (group.attributes for group in groups if self._sid_string(group.sid) == ADMINISTRATORS_SID),
            0,
        )
        elevation = self._information(token, TOKEN_ELEVATION_TYPE)
        return {
            "user_sid": self._identity_sid(token, TOKEN_USER),
            "default_owner_sid": self._identity_sid(token, TOKEN_OWNER),
            "administrators_enabled": bool(admin_attributes & SE_GROUP_ENABLED),
            "administrators_deny_only": bool(admin_attributes & SE_GROUP_USE_FOR_DENY_ONLY),
            "elevation_type": wintypes.DWORD.from_buffer(elevation).value,
            "integrity_sid": self._identity_sid(token, TOKEN_INTEGRITY_LEVEL),
        }

    def run(self, token, argv):
        command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        startup = StartupInfo(cb=ctypes.sizeof(StartupInfo))
        process = ProcessInformation()
        _checked(self.advapi.CreateProcessAsUserW(
            token, argv[0], command_line, None, None, False, CREATE_NO_WINDOW,
            None, None, ctypes.byref(startup), ctypes.byref(process),
        ), "CreateProcessAsUserW")
        try:
            wait_result = self.kernel.WaitForSingleObject(process.process, 60_000)
            if wait_result == WAIT_TIMEOUT:
                _checked(self.kernel.TerminateProcess(process.process, 1), "TerminateProcess")
                self.kernel.WaitForSingleObject(process.process, 5_000)
                raise TimeoutError("Limited-token probe did not exit within 60 seconds.")
            _checked(wait_result == WAIT_OBJECT_0, "WaitForSingleObject")
            exit_code = wintypes.DWORD()
            _checked(self.kernel.GetExitCodeProcess(process.process, ctypes.byref(exit_code)), "GetExitCodeProcess")
            return exit_code.value
        finally:
            self.kernel.CloseHandle(process.thread)
            self.kernel.CloseHandle(process.process)
