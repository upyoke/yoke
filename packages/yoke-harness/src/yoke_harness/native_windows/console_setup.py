"""Provision a fixed console-return task and desktop policy for one lab account."""

import base64

# Bump when the task's program or settings change; verify refuses an older record.
CONSOLE_TASK_VERSION = 2
STATUS_DIRECTORY = r"C:\ProgramData\YokeQaConsole"
STATUS_PATH = STATUS_DIRECTORY + r"\status.json"
EXECUTION_TIME_LIMIT = "PT2M"

# SYSTEM writes the record; the lab account may only read it. Each write lands
# whole: a temporary file in the same folder replaces status.json.
STATUS_WRITER = r"""
function Write-YokeConsoleStatus($record) {
 $existing=Get-Item -LiteralPath 'STATUS_PATH' -Force -ErrorAction SilentlyContinue
 if ($existing -and ($existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
  throw 'windows_console_status_path_invalid: STATUS_PATH is a folder or link; preserve it for inspection, remove it as administrator and rerun provisioning'
 }
 $temp=Join-Path 'STATUS_DIRECTORY' ('status-'+[guid]::NewGuid().ToString('N')+'.tmp')
 [IO.File]::WriteAllText($temp,(ConvertTo-Json -InputObject $record -Compress),[Text.UTF8Encoding]::new($false))
 Move-Item -LiteralPath $temp -Destination 'STATUS_PATH' -Force
}
""".replace("STATUS_PATH", STATUS_PATH).replace("STATUS_DIRECTORY", STATUS_DIRECTORY)


VALIDATE_ACCOUNT_PASSWORD = r"""
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class YokeConsoleLogon {
 [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
 public static extern bool LogonUser(string user,string domain,string password,int type,int provider,out IntPtr token);
 [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr token);
}
'@
$token=[IntPtr]::Zero
if (![YokeConsoleLogon]::LogonUser($name,$env:COMPUTERNAME,$password,2,0,[ref]$token)) {
 throw 'windows_console_credential_rejected: import the existing local Windows lab account password with yoke test-machine secret set --test-machine M --key desktop_password --value-file FILE, then rerun provisioning'
}
$null=[YokeConsoleLogon]::CloseHandle($token)
"""


RETURN_TO_CONSOLE = STATUS_WRITER + r"""
$ErrorActionPreference='Stop'
# A run Task Scheduler terminates keeps only this start record.
$record=[ordered]@{version=TASK_VERSION;started=[DateTime]::UtcNow.ToString('o')}
$statusFailure=$null
try { Write-YokeConsoleStatus $record } catch { $statusFailure=$_ }
$tscon=$null
$failure=$null
function Get-YokeLabSessions {
 $processes=Get-CimInstance Win32_Process -Filter "Name='explorer.exe' AND SessionId>0"
 @($processes | Where-Object { (Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid).Sid -eq $sid } |
  Select-Object -ExpandProperty SessionId -Unique)
}
try {
Add-Type @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class YokeConsole {
 [DllImport("kernel32.dll")] public static extern uint WTSGetActiveConsoleSessionId();
 [DllImport("wtsapi32.dll",SetLastError=true)]
 static extern bool WTSQuerySessionInformationW(IntPtr server,uint session,int info,out IntPtr value,out uint size);
 [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr value);
 public static object Query(uint session,int info) {
  IntPtr value; uint size;
  if(!WTSQuerySessionInformationW(IntPtr.Zero,session,info,out value,out size))
    throw new Win32Exception();
  try { return info==8 ? (object)Marshal.ReadInt32(value) : Marshal.PtrToStringUni(value); }
  finally { WTSFreeMemory(value); }
 }
}
'@
$record.outcome=. {
 $console=[YokeConsole]::WTSGetActiveConsoleSessionId()
 if ($console -eq [uint32]::MaxValue) {
  throw 'windows_console_detached: inspect the VM console and rerun provisioning'
 }
 $owned=Get-YokeLabSessions
 if ($console -in $owned) { return 'already_on_console' }
 if ([YokeConsole]::Query($console,5)) {
  throw 'windows_console_occupied: disconnect the other console user before resuming lab QA'
 }
 $disconnected=@($owned | Where-Object { [YokeConsole]::Query($_,8) -eq 4 })
 # A fast reconnect or sign-out can clear the disconnected session before the task runs.
 if (!$disconnected.Count) { return 'no_disconnected_session' }
 if ($disconnected.Count -ne 1) {
  throw 'windows_console_session_ambiguous: sign out duplicate lab sessions and reboot'
 }
 $null=& "$env:SystemRoot\System32\tscon.exe" $disconnected[0] /dest:console
 $tscon=$LASTEXITCODE
 if ($tscon) {
  throw "windows_console_return_failed: tscon exited $tscon; inspect Task Scheduler and the VM console"
 }
 'returned'
}
} catch {
 $failure=$_
 $record.outcome="failed: $($_.Exception.Message)"
} finally {
 $record.tscon_exit_code=$tscon
 try {
  $states='Active','Connected','ConnectQuery','Shadow','Disconnected','Idle','Listen','Reset','Down','Init'
  $console=[YokeConsole]::WTSGetActiveConsoleSessionId()
  $sessions=@(Get-YokeLabSessions | ForEach-Object {
   "session $_ "+$states[[YokeConsole]::Query($_,8)]+$(if ($_ -eq $console) { ' on console' } else { '' })
  })
  $record.session_state=if ($sessions.Count) { $sessions -join ', ' } else { 'no lab session' }
 } catch { $record.session_state="unavailable: $($_.Exception.Message)" }
 $record.ended=[DateTime]::UtcNow.ToString('o')
 try { Write-YokeConsoleStatus $record } catch { $statusFailure=$_ }
}
if ($failure) { throw $failure }
if ($statusFailure) { throw $statusFailure }
""".replace("TASK_VERSION", str(CONSOLE_TASK_VERSION))


def console_settings_script():
    """Return the setup script.

    The caller defines Assert-YokePrivateObject (private_root.GUARDS) earlier in
    the same PowerShell script.
    """
    # Task Scheduler retains a static action restricted to SYSTEM and Administrators.
    # The only embedded input is the local account SID resolved by the administrator.
    return STATUS_WRITER + r"""
$sid=(Get-LocalUser -Name $name).SID.Value
$statusRoot='STATUS_DIRECTORY'
$grants=[ordered]@{'S-1-5-18'='FullControl';'S-1-5-32-544'='FullControl';$sid='ReadAndExecute'}
function New-YokeStatusAcl {
 $acl=New-Object Security.AccessControl.DirectorySecurity
 $acl.SetAccessRuleProtection($true,$false)
 foreach ($grant in $grants.GetEnumerator()) {
  $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
   [Security.Principal.SecurityIdentifier]::new($grant.Key),[Security.AccessControl.FileSystemRights]$grant.Value,
   [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit','None','Allow'))
 }
 $acl
}
if (!(Test-Path -LiteralPath $statusRoot)) {
 Assert-YokePrivateObject (Split-Path -Parent $statusRoot) $true
 # Created with its final DACL and an Administrators owner, so neither ProgramData's
 # inherited Users rights nor the creating account ever apply.
 $created=New-YokeStatusAcl
 $created.SetOwner([Security.Principal.SecurityIdentifier]::new('S-1-5-32-544'))
 $null=[IO.Directory]::CreateDirectory($statusRoot,$created)
}
# Access only: SYSTEM keeps the ownership icacls assigns below.
$statusAcl=New-YokeStatusAcl
Assert-YokePrivateObject $statusRoot $true
& icacls.exe $statusRoot /setowner '*S-1-5-18' /Q | Out-Null
if ($LASTEXITCODE) { throw "windows_console_status_owner_failed: icacls exited $LASTEXITCODE; make SYSTEM the owner of $statusRoot and rerun provisioning" }
(Get-Item -LiteralPath $statusRoot).SetAccessControl($statusAcl)
$actual=Get-Acl -LiteralPath $statusRoot
$rules=@($actual.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]))
$sync=[Security.AccessControl.FileSystemRights]::Synchronize
if ($actual.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne 'S-1-5-18' -or !$actual.AreAccessRulesProtected -or $rules.Count -ne $grants.Count -or
    @($rules | Where-Object { $_.IsInherited -or $_.AccessControlType -ne 'Allow' -or !$grants.Contains($_.IdentityReference.Value) -or
      ($_.FileSystemRights -bor $sync) -ne ([Security.AccessControl.FileSystemRights]$grants[$_.IdentityReference.Value] -bor $sync) }).Count) {
 throw "windows_console_status_acl_failed: $statusRoot needs owner SYSTEM and a protected DACL of SYSTEM and Administrators Full plus the lab account Read; repair it and rerun provisioning"
}
# Only SYSTEM and Administrators may have left files here; refuse links and planted objects.
foreach ($child in @(Get-ChildItem -LiteralPath $statusRoot -Force)) { Assert-YokePrivateObject $child.FullName $false }
$profilePath=(Get-ItemProperty "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$sid").ProfileImagePath
$hive="Registry::HKEY_USERS\$sid"
$loaded=!(Test-Path $hive)
if ($loaded) {
 & reg.exe load "HKU\$sid" (Join-Path $profilePath 'NTUSER.DAT') | Out-Null
 if ($LASTEXITCODE) { throw 'windows_console_profile_unavailable: repair the lab account profile and retry' }
}
try {
 Set-ItemProperty "$hive\Control Panel\Desktop" -Name ScreenSaveActive -Value '0'
 Set-ItemProperty "$hive\Control Panel\Desktop" -Name ScreenSaverIsSecure -Value '0'
 $policy="$hive\Software\Microsoft\Windows\CurrentVersion\Policies\System"
 if (!(Test-Path -LiteralPath $policy)) { New-Item -Path $policy -Force | Out-Null }
 New-ItemProperty $policy -Name DisableLockWorkstation -PropertyType DWord -Value 1 -Force | Out-Null
} finally {
 if ($loaded) {
  [GC]::Collect()
  [GC]::WaitForPendingFinalizers()
  & reg.exe unload "HKU\$sid" | Out-Null
  if ($LASTEXITCODE) { throw 'windows_console_profile_unload_failed: unload the lab account hive and rerun' }
 }
}
$program=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('RETURN_PROGRAM'))
$header='$sid='+"'"+$sid+"'"
$encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes(($header+[Environment]::NewLine+$program)))
$scheduler=New-Object -ComObject Schedule.Service
$scheduler.Connect()
$definition=$scheduler.NewTask(0)
$definition.Settings.ExecutionTimeLimit='EXECUTION_TIME_LIMIT'
$definition.Settings.DisallowStartIfOnBatteries=$false
$definition.Settings.StopIfGoingOnBatteries=$false
$definition.Principal.UserId='SYSTEM'
$definition.Principal.LogonType=5
$definition.Principal.RunLevel=1
# A viewer that ends its RDP session raises a remote disconnect. A viewer closed
# before its RDP session took over can leave only the console disconnect, so both
# return the account; the script skips a session a viewer still holds Active.
foreach ($change in 2,4) { # TASK_CONSOLE_DISCONNECT, TASK_REMOTE_DISCONNECT
 $trigger=$definition.Triggers.Create(11) # TASK_TRIGGER_SESSION_STATE_CHANGE
 $trigger.UserId="$env:COMPUTERNAME\$name"
 $trigger.StateChange=$change
 $trigger.Delay='PT2S'
}
$action=$definition.Actions.Create(0)
$action.Path="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$action.Arguments="-NoLogo -NoProfile -NonInteractive -EncodedCommand $encoded"
$action.WorkingDirectory="$env:SystemRoot\System32"
$null=$scheduler.GetFolder('\').RegisterTaskDefinition(
 'YokeQa-ReturnToConsole',$definition,22,'SYSTEM',$null,5,'D:P(A;;GA;;;SY)(A;;GA;;;BA)')
# Verify passes on a fresh install before the first disconnect runs the task.
Write-YokeConsoleStatus ([ordered]@{version=TASK_VERSION;registered=[DateTime]::UtcNow.ToString('o')})
Write-Output 'Yoke Windows console setup ready. Reboot once, then run yoke test-machine verify.'
""".replace(
        "RETURN_PROGRAM", base64.b64encode(RETURN_TO_CONSOLE.encode()).decode("ascii")
    ).replace("STATUS_DIRECTORY", STATUS_DIRECTORY).replace(
        "EXECUTION_TIME_LIMIT", EXECUTION_TIME_LIMIT
    ).replace("TASK_VERSION", str(CONSOLE_TASK_VERSION))
