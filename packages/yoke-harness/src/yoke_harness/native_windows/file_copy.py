"""Copy one native Windows Test Machine file with the shared host-copy refusals.

The host opens the file first and reports what that open handle names: its
final path, its 8.3-expanded requested path, its hard-link count and
attributes, and the final path of the mission scratch root. This module
validates that report, and only then tells the host to stream base64 from the
same open handle, so the checked file is the file read. The go-ahead is a
one-time token file written over a second SSH command: Windows OpenSSH is not
proven to deliver a second stdin frame to a waiting reader. ``stream_remote_file``
decodes the stream straight into the destination and keeps any existing
destination on refusal.

The reader opens with read and write sharing, so a log another program is
still writing copies. Link and junction components are read from the path
itself before any lookup through them, because an SSH logon cannot traverse a
junction. The reader travels as a stdin frame behind a small bootstrap, which
keeps the encoded command line within Windows limits.
"""

import ntpath
import re
import secrets
from pathlib import PureWindowsPath

from yoke_contracts.machine_qa_failures import bounded_machine_qa_diagnostic
from yoke_contracts.windows_powershell import quote
from yoke_harness.native_windows.stdin_frame import READ_FRAME_SCRIPT, frame_bytes
from yoke_harness.remote_file_copy import (
    LINKED_EXIT,
    LOCKED_EXIT,
    NOT_ABSOLUTE_EXIT,
    NOT_REGULAR_EXIT,
    REFUSED_ROOT_EXIT,
    TOO_LARGE_EXIT,
    UNREADABLE_EXIT,
    exit_refusal,
    refusal,
    stream_remote_file,
)

# Win32 ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION.
_LOCK_ERRORS = "32,33"
# Win32 ERROR_UNTRUSTED_MOUNT_POINT: a junction an SSH logon may not traverse.
_UNTRUSTED_MOUNT_POINT = 448
# A multiple of 3, so only the last chunk carries base64 padding.
_CHUNK_BYTES = 48 * 1024
_REPARSE_POINT = 0x400
# The reader waits this long for the go-ahead file before it gives up.
_GO_AHEAD_SECONDS = 120
_GO_FILE = re.compile(r"\Ayoke-copy-[0-9a-f]{32}\.go\Z")

BOOTSTRAP = READ_FRAME_SCRIPT + (
    "$reader=[Text.Encoding]::UTF8.GetString((Read-YokeFrame)); "
    "& ([scriptblock]::Create($reader))"
)

_READER = f"""
Add-Type -Namespace YokeCopy -Name Native -MemberDefinition @'
[DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
public static extern Microsoft.Win32.SafeHandles.SafeFileHandle CreateFileW(string name,uint access,uint share,IntPtr security,uint disposition,uint flags,IntPtr template);
[DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
public static extern uint GetFinalPathNameByHandleW(Microsoft.Win32.SafeHandles.SafeFileHandle handle,System.Text.StringBuilder buffer,uint size,uint flags);
[DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
public static extern uint GetLongPathNameW(string name,System.Text.StringBuilder buffer,uint size);
[DllImport("kernel32.dll",SetLastError=true)]
public static extern bool GetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle handle,byte[] information);
'@
$native=[YokeCopy.Native]
function Get-YokeCause($record){{$e=$record.Exception; while($e.InnerException){{$e=$e.InnerException}}; $e}}
function Get-YokeFinal($handle){{$buffer=[Text.StringBuilder]::new(32768); if($native::GetFinalPathNameByHandleW($handle,$buffer,32768,0) -eq 0){{return $null}}; $buffer.ToString()}}
function Get-YokeOpenFinal($name){{
 $handle=$native::CreateFileW($name,0x80,7,[IntPtr]::Zero,3,0x02000000,[IntPtr]::Zero)
 if($handle.IsInvalid){{return $null}}
 try{{Get-YokeFinal $handle}}finally{{$handle.Dispose()}}
}}
$report=[ordered]@{{}}
if($root){{
 $handle=$native::CreateFileW($root,0x80,7,[IntPtr]::Zero,3,0x02000000,[IntPtr]::Zero)
 $rootError=[Runtime.InteropServices.Marshal]::GetLastWin32Error()
 if($handle.IsInvalid){{$report.root_state=if($rootError -in 2,3){{'absent'}}else{{'unknown'}}}}
 else{{try{{$report.root=Get-YokeFinal $handle; $report.root_state=if($report.root){{'present'}}else{{'unknown'}}}}finally{{$handle.Dispose()}}}}
}}
$probe=$p
while($probe){{$found=Get-YokeOpenFinal $probe; if($found){{$report.ancestor=$found; break}}; $probe=[IO.Path]::GetDirectoryName($probe)}}
$chain=[Collections.Generic.List[string]]::new(); $step=$p
while($step){{$chain.Insert(0,$step); $step=[IO.Path]::GetDirectoryName($step)}}
foreach($step in $chain){{
 try{{$attributes=[IO.File]::GetAttributes($step)}}catch{{break}}
 if($attributes -band [IO.FileAttributes]::ReparsePoint){{$report.error='linked'; break}}
}}
$s=$null
if(-not $report.error){{
 try{{$s=[IO.File]::Open($p,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]'ReadWrite,Delete')}}catch{{
  $cause=Get-YokeCause $_; $win32=$cause.HResult -band 0xFFFF
  $report.error=if($cause -is [IO.FileNotFoundException] -or $cause -is [IO.DirectoryNotFoundException]){{'missing'}}
   elseif($cause -is [UnauthorizedAccessException]){{if([IO.Directory]::Exists($p)){{'directory'}}else{{'unreadable'}}}}
   elseif($win32 -in {_LOCK_ERRORS}){{'locked'}}
   elseif($win32 -eq {_UNTRUSTED_MOUNT_POINT}){{'linked'}}
   else{{'failed: '+$cause.Message}}
 }}
}}
if($s){{
 $information=[byte[]]::new(52)
 if($native::GetFileInformationByHandle($s.SafeFileHandle,$information)){{
  $report.attributes=[BitConverter]::ToUInt32($information,0)
  $report.links=[BitConverter]::ToUInt32($information,40)
 }}
 $report.final=Get-YokeFinal $s.SafeFileHandle
 $long=[Text.StringBuilder]::new(32768)
 if($native::GetLongPathNameW($p,$long,32768)){{$report.long=$long.ToString()}}
 $report.length=$s.Length
}}
if($s){{$go=Join-Path ([IO.Path]::GetTempPath()) ('yoke-copy-'+[guid]::NewGuid().ToString('N')+'.go'); $report.go=$go}}
[Console]::Out.WriteLine(($report | ConvertTo-Json -Compress)); [Console]::Out.Flush()
if(-not $s){{exit 0}}
try{{
 $deadline=[DateTime]::UtcNow.AddSeconds({_GO_AHEAD_SECONDS})
 while(-not [IO.File]::Exists($go)){{
  if([DateTime]::UtcNow -gt $deadline){{[Console]::Error.WriteLine('the go-ahead file '+$go+' never arrived'); exit 1}}
  Start-Sleep -Milliseconds 200
 }}
 $given=[IO.File]::ReadAllText($go); Remove-Item -LiteralPath $go -Force
 if($given -cne $nonce){{[Console]::Error.WriteLine('the go-ahead file '+$go+' held another token'); exit 1}}
 $out=[Console]::OpenStandardOutput(); $buffer=[byte[]]::new({_CHUNK_BYTES})
 while($true){{
  $n=0; while($n -lt $buffer.Length){{$read=$s.Read($buffer,$n,$buffer.Length-$n); if($read -le 0){{break}}; $n+=$read}}
  if($n -gt 0){{$text=[Text.Encoding]::ASCII.GetBytes([Convert]::ToBase64String($buffer,0,$n)); $out.Write($text,0,$text.Length)}}
  if($n -lt $buffer.Length){{break}}
 }}
 $out.Flush()
}}catch{{
 $cause=Get-YokeCause $_
 if($cause -is [UnauthorizedAccessException]){{exit {UNREADABLE_EXIT}}}
 if($cause -is [IO.IOException] -and ($cause.HResult -band 0xFFFF) -in {_LOCK_ERRORS}){{exit {LOCKED_EXIT}}}
 throw
}}finally{{$s.Dispose()}}
"""

_REPORTED_ERRORS = {
    "directory": NOT_REGULAR_EXIT,
    "unreadable": UNREADABLE_EXIT,
    "locked": LOCKED_EXIT,
    "linked": LINKED_EXIT,
}


def reader_script(path: str, refused_root: str, nonce: str) -> str:
    """The PowerShell reader for one literal Windows path."""
    return (
        f"$p={quote(path)}; $root={quote(refused_root)}; $nonce={quote(nonce)}"
        + _READER
    )


def _plain(value):
    """A final path without its ``\\\\?\\`` prefix, or None."""
    if not isinstance(value, str) or not value:
        return None
    if value.startswith("\\\\?\\UNC\\"):
        return "\\\\" + value[len("\\\\?\\UNC\\"):]
    if value.startswith("\\\\?\\"):
        return value[len("\\\\?\\"):]
    return value


def _inside(candidate: str, root: str) -> bool:
    selected, refused = PureWindowsPath(candidate), PureWindowsPath(root)
    return selected == refused or refused in selected.parents


def _count(report: dict, key: str) -> int | None:
    value = report.get(key)
    return value if type(value) is int else None


def validate_report(report, *, path, max_bytes, refused_root, secret_values=()):
    """Refuse unless the host's report names one plain, bounded file.

    Scratch containment runs first, on the final paths the host resolved, so
    no other refusal reveals which names exist under the scratch root. A
    protected root the host confirmed absent holds nothing; one it could not
    inspect refuses before any other classification.
    """
    def refuse(code):
        return exit_refusal(code, path, max_bytes, refused_root, "")

    root = _plain(report.get("root"))
    state = report.get("root_state")
    if refused_root and not (state == "absent" or (state == "present" and root)):
        # Fail closed: a root the host could not inspect may still hold the
        # path. Only a confirmed-absent root holds nothing.
        raise refusal(
            "host_copy_path_in_mission_scratch",
            f"the Test Machine could not confirm the identity of {refused_root}, "
            f"so {path} cannot be proven outside the mission scratch directory",
            "Check the host with `yoke test-machine verify`, then retry the copy",
        )
    reached = [_plain(report.get(key)) for key in ("ancestor", "final")]
    if root and any(name and _inside(name, root) for name in reached):
        raise refuse(REFUSED_ROOT_EXIT)
    error = report.get("error")
    if error == "missing":
        raise refusal(
            "host_copy_file_missing",
            f"{path} does not exist on the Test Machine",
            "List the folder with host-command -- powershell -NoProfile -Command "
            "\"Get-ChildItem -Force -LiteralPath 'DIR'\" and pass the file's exact path",
        )
    if error in _REPORTED_ERRORS:
        raise refuse(_REPORTED_ERRORS[error])
    if error is not None:
        detail = bounded_machine_qa_diagnostic(str(error), tuple(secret_values))
        raise exit_refusal(1, path, max_bytes, refused_root, detail)
    final, long = _plain(report.get("final")), _plain(report.get("long"))
    links, attributes = _count(report, "links"), _count(report, "attributes")
    if (
        not final
        or not long
        or PureWindowsPath(final) != PureWindowsPath(long)
        or links != 1
        or attributes is None
        or attributes & _REPARSE_POINT
    ):
        raise refuse(LINKED_EXIT)
    length = _count(report, "length")
    if length is None or length > max_bytes:
        raise refuse(TOO_LARGE_EXIT)


def go_ahead_script(go: str, nonce: str) -> str:
    """Write the token beside the go-ahead file, then rename it into place."""
    partial = quote(go + ".partial")
    return (
        f"[IO.File]::WriteAllText({partial},{quote(nonce)}); "
        f"Move-Item -LiteralPath {partial} -Destination {quote(go)}"
    )


def send_go_ahead(transport, go, nonce, *, path):
    """Tell the waiting reader, over a second SSH command, to stream its file.

    Windows OpenSSH delivers the reader's first stdin frame, but a later frame
    on the same session is not proven to arrive, so the go-ahead travels as a
    one-time token file at the path the reader named.
    """
    named = PureWindowsPath(go) if isinstance(go, str) else None
    if named is None or not named.is_absolute() or not _GO_FILE.match(named.name):
        raise exit_refusal(1, path, 0, "", "the host named no valid go-ahead file")
    result = transport._run(go_ahead_script(go, nonce), timeout=60)
    if result.returncode:
        detail = bounded_machine_qa_diagnostic(
            f"{result.stderr or ''}", tuple(getattr(transport, "secret_values", ()))
        )
        raise exit_refusal(
            result.returncode, path, 0, "", f"the go-ahead was not delivered: {detail}"
        )


def copy_windows_file(transport, path, destination, *, max_bytes, refused_root):
    """Stream ``path`` from the Windows host into ``destination``.

    ``..`` resolves before the lexical scratch guard; the host report then
    repeats the guard on resolved final paths before any byte is sent.
    """
    def refuse(code):
        return exit_refusal(code, path, max_bytes, refused_root, "")

    if not PureWindowsPath(path).is_absolute():
        raise refuse(NOT_ABSOLUTE_EXIT)
    resolved = ntpath.normpath(path)
    if _inside(resolved, refused_root):
        raise refuse(REFUSED_ROOT_EXIT)
    secret_values = tuple(getattr(transport, "secret_values", ()))

    def preflight(report):
        validate_report(
            report,
            path=path,
            max_bytes=max_bytes,
            refused_root=refused_root,
            secret_values=secret_values,
        )
        send_go_ahead(transport, report.get("go"), nonce, path=path)
        return b""

    nonce = secrets.token_hex(16)
    script = reader_script(resolved, refused_root, nonce)
    return stream_remote_file(
        transport._ssh_argv(BOOTSTRAP),
        destination,
        path=path,
        max_bytes=max_bytes,
        refused_root=refused_root,
        secret_values=secret_values,
        stdin_payload=frame_bytes(script.encode("utf-8")).encode("ascii"),
        preflight=preflight,
    )


__all__ = [
    "BOOTSTRAP",
    "copy_windows_file",
    "go_ahead_script",
    "reader_script",
    "send_go_ahead",
    "validate_report",
]
