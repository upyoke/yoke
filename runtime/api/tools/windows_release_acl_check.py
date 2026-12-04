"""Check that the installer gave a Windows CLI release folder its access, for the installer proofs.

The fix ran when the release folder has a protected DACL that the installing
user owns, with that user's own explicit full-control entry for the whole tree,
no write grant for anyone but that user, SYSTEM and Administrators, and a lease
that inherits the user's full control. Owner rights do not count: the entry
must name the user's SID.
"""

import ctypes
from ctypes import wintypes


SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"
FULL_CONTROL = 0x001F01FF
WRITE_ACCESS = 0x00000156 | 0x000D0000 | 0x50000000  # data, attributes, delete, DAC, owner, generic
OBJECT_AND_CONTAINER_INHERIT = 0x01 | 0x02
INHERITED_ACE = 0x10
ACCESS_ALLOWED_ACE_TYPE = 0x00
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
SE_FILE_OBJECT = 1
SE_DACL_PROTECTED = 0x1000
ACCESS_DENIED_TYPES = {0x01, 0x06, 0x0A, 0x0C}
TOKEN_QUERY = 0x0008
TOKEN_USER = 1


class _AceHeader(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_uint16)]


class _AccessAce(ctypes.Structure):
    _fields_ = [("header", _AceHeader), ("mask", wintypes.DWORD), ("sid_start", wintypes.DWORD)]


def _apis():
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    out = ctypes.POINTER(ctypes.c_void_p)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, out, out, out, out, out]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, out]
    advapi.GetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)]
    return advapi, kernel


def _checked(success, operation, path):
    if not success:
        raise OSError(f"{operation} failed for {path}: {ctypes.WinError(ctypes.get_last_error())}")


def _sid_string(advapi, kernel, sid):
    rendered = wintypes.LPWSTR()
    _checked(advapi.ConvertSidToStringSidW(sid, ctypes.byref(rendered)), "ConvertSidToStringSidW", "a SID")
    try:
        return rendered.value
    finally:
        kernel.LocalFree(rendered)


def describe(path):
    """Return (owner SID, DACL protected, [(kind, flags, mask, sid)]) for a file or folder."""
    advapi, kernel = _apis()
    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    status = advapi.GetNamedSecurityInfoW(
        str(path), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if status:
        raise OSError(f"GetNamedSecurityInfoW failed for {path}: {ctypes.FormatError(status).strip()}")
    try:
        control, revision = wintypes.WORD(), wintypes.DWORD()
        _checked(advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)),
                 "GetSecurityDescriptorControl", path)
        entries = []
        count = ctypes.cast(dacl, ctypes.POINTER(ctypes.c_uint16 * 4)).contents[2] if dacl.value else 0
        for index in range(count):
            ace = ctypes.c_void_p()
            _checked(advapi.GetAce(dacl, index, ctypes.byref(ace)), "GetAce", path)
            entry = ctypes.cast(ace, ctypes.POINTER(_AccessAce)).contents
            # Only the basic allow and deny types keep their SID at this offset.
            sid = (_sid_string(advapi, kernel, ace.value + _AccessAce.sid_start.offset)
                   if entry.header.kind < 2 else None)
            entries.append((entry.header.kind, entry.header.flags, entry.mask, sid))
        return _sid_string(advapi, kernel, owner.value), bool(control.value & SE_DACL_PROTECTED), entries
    finally:
        kernel.LocalFree(descriptor)


def current_user_sid():
    advapi, kernel = _apis()
    token = wintypes.HANDLE()
    _checked(advapi.OpenProcessToken(kernel.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)),
             "OpenProcessToken", "this process")
    try:
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        _checked(advapi.GetTokenInformation(token, TOKEN_USER, buffer, size, ctypes.byref(size)),
                 "GetTokenInformation(TokenUser)", "this process")
        return _sid_string(advapi, kernel, ctypes.c_void_p.from_buffer(buffer).value)
    finally:
        kernel.CloseHandle(token)


def release_access_problems(generation, installer_sid):
    """Return what is wrong with a release folder's access for the installing user; empty when correct."""
    owner, protected, entries = describe(generation)
    problems = []
    if owner != installer_sid:
        problems.append(f"release folder owner is {owner}, not the installing user {installer_sid}")
    if not protected:
        problems.append("release folder DACL is not protected")
    if not any(kind == ACCESS_ALLOWED_ACE_TYPE and sid == installer_sid and not flags & INHERITED_ACE
               and flags & OBJECT_AND_CONTAINER_INHERIT == OBJECT_AND_CONTAINER_INHERIT and mask == FULL_CONTROL
               for kind, flags, mask, sid in entries):
        problems.append("release folder has no explicit inheritable full-control entry for the installing user")
    writers = sorted({sid or f"ACE type {kind:#x}" for kind, _flags, mask, sid in entries
                      if kind not in ACCESS_DENIED_TYPES and mask & WRITE_ACCESS
                      and sid not in {installer_sid, SYSTEM_SID, ADMINISTRATORS_SID}})
    if writers:
        problems.append(f"release folder grants write access to {', '.join(writers)}")
    _owner, _protected, lease_entries = describe(generation / "lease")
    if not any(kind == ACCESS_ALLOWED_ACE_TYPE and sid == installer_sid and flags & INHERITED_ACE
               and mask == FULL_CONTROL for kind, flags, mask, sid in lease_entries):
        problems.append("lease does not inherit full control for the installing user")
    return problems
