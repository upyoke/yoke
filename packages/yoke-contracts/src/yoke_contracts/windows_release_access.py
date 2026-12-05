"""Windows access for a new Yoke CLI release folder.

Python 3.12.4 and later give a ``tempfile.mkdtemp`` folder a protected DACL
for SYSTEM, Administrators and OWNER RIGHTS. An elevated install therefore
leaves a release that Administrators owns and that the same person's
filtered token, or another user of that home, cannot open. This replaces that
DACL before anything is written into the folder: the installing user owns it
and, with SYSTEM and Administrators, keeps full control; every other principal
that the parent passes read access to its whole tree keeps just its inherited
read and execute bits, after every read deny the parent passes down, so
no one but the installing user, who already controls the parent, gains write
access. Another user of the home can run the release only if the uv cache and
the Python that built it are readable to them too: uv hard-links package files
from its cache, and a hard link keeps the cache file's access list. Volumes
without persistent ACLs keep their folder as created. The installer embeds
this file and runs it with exec, so it imports only the standard library.
"""

import ctypes
from ctypes import wintypes

SYSTEM_SID = "S-1-5-18"
ADMINISTRATORS_SID = "S-1-5-32-544"
# Creator owner, creator group and owner rights describe roles, not readers.
ROLE_SIDS = {"S-1-3-0", "S-1-3-1", "S-1-3-4"}
READ_AND_EXECUTE = 0x001200A9  # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE
FILE_READ_DATA = 0x00000001
GENERIC_ALL = 0x10000000
GENERIC_FILE_RIGHTS = {  # GENERIC_READ, GENERIC_WRITE, GENERIC_EXECUTE, GENERIC_ALL
    0x80000000: 0x00120089, 0x40000000: 0x00120116, 0x20000000: 0x001200A0, GENERIC_ALL: 0x001F01FF,
}
ACCESS_ALLOWED_ACE_TYPE = 0x00
ACCESS_DENIED_ACE_TYPE = 0x01
BASIC_ACE_TYPES = {ACCESS_ALLOWED_ACE_TYPE, ACCESS_DENIED_ACE_TYPE}
# Object, callback and callback-object denies: their conditions cannot be copied exactly.
UNCOPYABLE_DENY_TYPES = {0x06, 0x0A, 0x0C}
OBJECT_INHERIT_ACE = 0x01
CONTAINER_INHERIT_ACE = 0x02
NO_PROPAGATE_INHERIT_ACE = 0x04
SE_FILE_OBJECT = 1
TOKEN_QUERY = 0x0008
TOKEN_USER = 1
OWNER_SECURITY_INFORMATION = 0x00000001
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SDDL_REVISION_1 = 1
FILE_PERSISTENT_ACLS = 0x00000008


class ReleaseAccessError(OSError):
    """The release folder's access could not be read or set."""


class _AceHeader(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("size", ctypes.c_uint16)]


class _AccessAce(ctypes.Structure):
    _fields_ = [("header", _AceHeader), ("mask", wintypes.DWORD), ("sid_start", wintypes.DWORD)]


class _Api:
    def __init__(self):
        self.advapi = ctypes.WinDLL("advapi32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        pointer_out = ctypes.POINTER(ctypes.c_void_p)
        self.kernel.GetCurrentProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.LocalFree.argtypes = [ctypes.c_void_p]
        self.kernel.LocalFree.restype = ctypes.c_void_p
        self.advapi.OpenProcessToken.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        self.advapi.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD)]
        self.advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        self.advapi.GetNamedSecurityInfoW.argtypes = [
            wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, pointer_out, pointer_out,
            pointer_out, pointer_out, pointer_out]
        self.advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
        self.advapi.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, pointer_out]
        self.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, pointer_out, ctypes.c_void_p]
        self.advapi.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        self.kernel.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        self.kernel.GetVolumeInformationW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]

    def failed(self, operation, path):
        error = ctypes.get_last_error()
        return ReleaseAccessError(
            f"{operation} failed for {path}: {ctypes.FormatError(error).strip()} (Windows error {error})")

    def keeps_acls(self, path):
        """Return whether the volume holding path stores access lists (FAT and exFAT do not)."""
        volume = ctypes.create_unicode_buffer(1024)
        if not self.kernel.GetVolumePathNameW(str(path), volume, len(volume)):
            raise self.failed("GetVolumePathNameW", path)
        flags = wintypes.DWORD()
        if not self.kernel.GetVolumeInformationW(volume.value, None, 0, None, None, ctypes.byref(flags), None, 0):
            raise self.failed("GetVolumeInformationW", volume.value)
        return bool(flags.value & FILE_PERSISTENT_ACLS)

    def sid_string(self, sid):
        rendered = wintypes.LPWSTR()
        if not self.advapi.ConvertSidToStringSidW(sid, ctypes.byref(rendered)):
            raise self.failed("ConvertSidToStringSidW", "a parent access entry")
        try:
            return rendered.value
        finally:
            self.kernel.LocalFree(rendered)

    def current_user_sid(self):
        token = wintypes.HANDLE()
        if not self.advapi.OpenProcessToken(self.kernel.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
            raise self.failed("OpenProcessToken", "the installing process")
        try:
            size = wintypes.DWORD()
            self.advapi.GetTokenInformation(token, TOKEN_USER, None, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            if not self.advapi.GetTokenInformation(token, TOKEN_USER, buffer, size, ctypes.byref(size)):
                raise self.failed("GetTokenInformation(TokenUser)", "the installing process")
            return self.sid_string(ctypes.c_void_p.from_buffer(buffer).value)
        finally:
            self.kernel.CloseHandle(token)


def inherited_entries(api, parent):
    """Return (kind, flags, mask, sid) for each parent entry that passes to children.

    A NULL DACL passes nothing down, so it yields no entries and a private release.
    """
    dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    status = api.advapi.GetNamedSecurityInfoW(
        str(parent), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
        None, None, ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if status:
        raise ReleaseAccessError(f"GetNamedSecurityInfoW failed for {parent}: "
                                 f"{ctypes.FormatError(status).strip()} (Windows error {status})")
    try:
        if not dacl.value:
            return []
        count = ctypes.cast(dacl, ctypes.POINTER(ctypes.c_uint16 * 4)).contents[2]
        entries = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not api.advapi.GetAce(dacl, index, ctypes.byref(ace)):
                raise api.failed("GetAce", parent)
            entry = ctypes.cast(ace, ctypes.POINTER(_AccessAce)).contents
            flags = entry.header.flags
            if not flags & (OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE):
                continue
            kind = entry.header.kind
            # Only the basic types keep their SID at this offset; the others are judged by kind alone.
            sid = api.sid_string(ace.value + _AccessAce.sid_start.offset) if kind in BASIC_ACE_TYPES else None
            entries.append((kind, flags, entry.mask, sid))
        return entries
    finally:
        api.kernel.LocalFree(descriptor)


def _file_rights(mask):
    """Map generic rights to the file rights they grant, as an inherited entry would."""
    for generic, specific in GENERIC_FILE_RIGHTS.items():
        if mask & generic:
            mask = (mask & ~generic) | specific
    return mask


def release_folder_sddl(user_sid, entries):
    """Build the release folder's protected DACL from the parent entries that pass to children.

    An allow counts only when it reaches the whole tree (object and container
    inherit, no no-propagate flag), and then grants just its read and execute
    bits. Every deny that reaches any child is copied first for the whole tree,
    which can only narrow access. A deny this cannot copy exactly (a creator
    role, an object or conditional entry) leaves the release private to the
    installer, SYSTEM and Administrators.
    """
    full = "".join(f"(A;OICI;FA;;;{sid})" for sid in (user_sid, SYSTEM_SID, ADMINISTRATORS_SID))
    private = f"O:{user_sid}D:P{full}"
    skip = {user_sid, SYSTEM_SID, ADMINISTRATORS_SID, *ROLE_SIDS}
    denies, readers = [], []
    whole_tree = OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
    for kind, flags, mask, sid in entries:
        rights = _file_rights(mask)
        if kind == ACCESS_DENIED_ACE_TYPE and sid in ROLE_SIDS:
            return private  # Inheritance would rewrite a creator entry; a copy would not.
        if kind == ACCESS_DENIED_ACE_TYPE:
            if rights & READ_AND_EXECUTE:
                denies.append(f"(D;OICI;{rights & READ_AND_EXECUTE:#x};;;{sid})")
        elif kind in UNCOPYABLE_DENY_TYPES:
            return private
        elif (kind == ACCESS_ALLOWED_ACE_TYPE and rights & FILE_READ_DATA and sid not in skip
              and flags & whole_tree == whole_tree and not flags & NO_PROPAGATE_INHERIT_ACE):
            readers.append(f"(A;OICI;{rights & READ_AND_EXECUTE:#x};;;{sid})")
    return f"O:{user_sid}D:P{''.join(dict.fromkeys(denies))}{full}{''.join(dict.fromkeys(readers))}"


def share_release_folder(path):
    """Give a new, empty release folder its owner, full control and inherited read access."""
    api = _Api()
    if not api.keeps_acls(path):
        return
    sddl = release_folder_sddl(api.current_user_sid(), inherited_entries(api, path.parent))
    descriptor = ctypes.c_void_p()
    if not api.advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, SDDL_REVISION_1, ctypes.byref(descriptor), None):
        raise api.failed("ConvertStringSecurityDescriptorToSecurityDescriptorW", path)
    try:
        flags = OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        if not api.advapi.SetFileSecurityW(str(path), flags, descriptor):
            raise api.failed("SetFileSecurityW", path)
    finally:
        api.kernel.LocalFree(descriptor)
