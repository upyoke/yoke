"""Copy one native Windows Test Machine file with the shared host-copy refusals.

The PowerShell reader checks the target, then writes it as base64 on stdout,
which ``stream_remote_file`` decodes straight into the destination. Each
refusal exits with a ``remote_file_copy`` code, so Windows names the same
reason and recovery as the macOS and Linux readers. The reader opens the file
with read and write sharing, so a log another program is still writing copies;
a program that refuses all readers gets the named locked refusal. Links and
junctions are found from the path's own components before any lookup through
them, because an SSH logon cannot traverse a junction.
"""

import ntpath
from pathlib import PureWindowsPath

from yoke_contracts.windows_powershell import quote
from yoke_harness.remote_file_copy import (
    LINKED_EXIT,
    LOCKED_EXIT,
    MISSING_EXIT,
    NOT_ABSOLUTE_EXIT,
    NOT_REGULAR_EXIT,
    REFUSED_ROOT_EXIT,
    TOO_LARGE_EXIT,
    UNREADABLE_EXIT,
    exit_refusal,
    stream_remote_file,
)

# Win32 ERROR_SHARING_VIOLATION and ERROR_LOCK_VIOLATION.
_LOCK_ERRORS = "32,33"
# A multiple of 3, so only the last chunk carries base64 padding.
_CHUNK_BYTES = 48 * 1024

_READER = f"""
function Get-YokeCause($record){{$e=$record.Exception; while($e.InnerException){{$e=$e.InnerException}}; $e}}
$fso=New-Object -ComObject Scripting.FileSystemObject
function Get-YokeShort($path){{
 if($fso.FolderExists($path)){{return $fso.GetFolder($path).ShortPath.TrimEnd('\\')}}
 if($fso.FileExists($path)){{return $fso.GetFile($path).ShortPath}}
 $null
}}
if($root -and ($rootShort=Get-YokeShort $root)){{
 $probe=$p
 while($probe -and -not ($fso.FolderExists($probe) -or $fso.FileExists($probe))){{$probe=[IO.Path]::GetDirectoryName($probe)}}
 if($probe){{
  $short=Get-YokeShort $probe
  if($short -ieq $rootShort -or $short.StartsWith($rootShort+'\\',[StringComparison]::OrdinalIgnoreCase)){{exit {REFUSED_ROOT_EXIT}}}
 }}
}}
$chain=[Collections.Generic.List[string]]::new(); $step=$p
while($step){{$chain.Insert(0,$step); $step=[IO.Path]::GetDirectoryName($step)}}
foreach($step in $chain){{
 try{{$attributes=[IO.File]::GetAttributes($step)}}catch{{break}}
 if($attributes -band [IO.FileAttributes]::ReparsePoint){{exit {LINKED_EXIT}}}
}}
if(!(Test-Path -LiteralPath $p)){{exit {MISSING_EXIT}}}
try{{$entry=Get-Item -Force -LiteralPath $p}}catch{{
 if((Get-YokeCause $_) -is [UnauthorizedAccessException]){{exit {UNREADABLE_EXIT}}}; throw}}
if($entry.PSIsContainer){{exit {NOT_REGULAR_EXIT}}}
if($entry.Length -gt $max){{exit {TOO_LARGE_EXIT}}}
$s=$null
try{{
 $s=[IO.File]::Open($p,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]'ReadWrite,Delete')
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
}}finally{{if($null -ne $s){{$s.Dispose()}}}}
"""


def reader_script(path: str, max_bytes: int, refused_root: str) -> str:
    """The PowerShell reader for one literal Windows path."""
    return f"$p={quote(path)}; $max={int(max_bytes)}; $root={quote(refused_root)}" + _READER


def copy_windows_file(transport, path, destination, *, max_bytes, refused_root):
    """Stream ``path`` from the Windows host into ``destination``.

    ``..`` resolves before the mission scratch guard, so no traversal reaches
    the scratch root and no refusal reveals which names exist there. The host
    repeats the guard on 8.3 short forms, which name every alias of one path
    the same way, before it checks for links or missing files.
    """
    def refuse(code):
        return exit_refusal(code, path, max_bytes, refused_root, "")

    if not PureWindowsPath(path).is_absolute():
        raise refuse(NOT_ABSOLUTE_EXIT)
    resolved = ntpath.normpath(path)
    selected, refused = PureWindowsPath(resolved), PureWindowsPath(refused_root)
    if selected == refused or refused in selected.parents:
        raise refuse(REFUSED_ROOT_EXIT)
    return stream_remote_file(
        transport._ssh_argv(reader_script(resolved, max_bytes, refused_root)),
        destination,
        path=path,
        max_bytes=max_bytes,
        refused_root=refused_root,
        secret_values=tuple(getattr(transport, "secret_values", ())),
    )


__all__ = ["copy_windows_file", "reader_script"]
