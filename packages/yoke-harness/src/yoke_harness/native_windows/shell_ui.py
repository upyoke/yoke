"""Clear Windows shell UI that holds the test user's foreground after reset.

An open Start menu, search pane or action center keeps keyboard focus, and the
terminal bridge's AppActivate cannot take focus from it. Only the test user's
interactive session can see its foreground window, so the check runs as a
hidden desktop task. Stopping the shell host closes its UI; Windows starts the
host again. Escape is never sent: it would reach whatever Windows focuses next.
"""

import json
import subprocess

from yoke_contracts.test_machine_types import HostActionResult

SHELL_UI_PROCESSES = ("StartMenuExperienceHost", "SearchHost", "ShellExperienceHost")
RECEIPT = "YOKE_RESET_SHELL_UI "
ERROR_CODE = "windows_reset_shell_ui_dismiss_failed"
RECOVERY = (
    "The desktop task could not check or clear the shell UI holding the test "
    "user's foreground. Run yoke test-machine verify to check the console "
    "session, then rerun yoke test-machine reset."
)

SELECTION = r"""Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class YokeForeground {
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr handle,out uint processId);
}
'@
function Get-YokeForegroundProcessId {
 $handle=[YokeForeground]::GetForegroundWindow()
 if($handle -eq [IntPtr]::Zero){return 0}
 $owner=[uint32]0
 [void][YokeForeground]::GetWindowThreadProcessId($handle,[ref]$owner)
 [int]$owner
}
""" + "$shellUi=@(" + ",".join(f"'{name}'" for name in SHELL_UI_PROCESSES) + ")\n"

DISMISS = r"""$session=(Get-Process -Id $PID).SessionId
function Get-YokeForegroundName {
 $owner=Get-YokeForegroundProcessId
 $process=if($owner){Get-Process -Id $owner -ErrorAction SilentlyContinue}
 if($process){[pscustomobject]@{name=$process.ProcessName;session=$process.SessionId}}
 else{[pscustomobject]@{name='';session=-1}}
}
$foreground=Get-YokeForegroundName
$stopped=@()
if($foreground.session -eq $session -and $shellUi -contains $foreground.name){
 # One shell host can own the foreground while another draws the UI: the
 # open Start menu's search box belongs to SearchHost. Stop every shell host.
 $hosts=@(Get-Process -Name $shellUi -ErrorAction SilentlyContinue | Where-Object SessionId -eq $session)
 foreach($shellHost in $hosts){Stop-Process -Id $shellHost.Id -Force -ErrorAction SilentlyContinue}
 $stoppedIds=@($hosts | ForEach-Object {$_.Id})
 # Windows starts each shell host again on its own; record whether it did.
 $deadline=[DateTime]::UtcNow.AddSeconds(15)
 do {
  $missing=@($hosts | Where-Object {
   $name=$_.ProcessName
   !@(Get-Process -Name $name -ErrorAction SilentlyContinue | Where-Object {
    $_.SessionId -eq $session -and $stoppedIds -notcontains $_.Id
   }).Count
  })
  if(!$missing.Count){break}
  Start-Sleep -Milliseconds 250
 } while([DateTime]::UtcNow -lt $deadline)
 $missingIds=@($missing | ForEach-Object {$_.Id})
 $stopped=@($hosts | ForEach-Object {
  @{process=$_.ProcessName;id=$_.Id;restarted=($missingIds -notcontains $_.Id)}
 })
}
$after=(Get-YokeForegroundName).name
Write-Output ('YOKE_RESET_SHELL_UI '+(ConvertTo-Json -Compress -Depth 3 -InputObject @{foreground=$foreground.name;stopped=@($stopped);foreground_after=$after}))
"""


def dismiss_shell_ui(control):
    """Stop every shell host when one owns the foreground window, and record it."""
    from yoke_harness.native_windows.desktop import desktop_script

    script = "$ErrorActionPreference='Stop'\n" + SELECTION + DISMISS
    try:
        completed = desktop_script(control, script, timeout=60, hidden=True)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        detail = str(exc)
    else:
        receipts = [
            line[len(RECEIPT):] for line in (completed.stdout or "").splitlines()
            if line.startswith(RECEIPT)
        ]
        if completed.returncode == 0 and len(receipts) == 1:
            return HostActionResult(True, {"shell_ui": json.loads(receipts[0])})
        detail = (completed.stderr or "").strip() or (
            f"exit {completed.returncode}" if completed.returncode else "missing shell UI receipt"
        )
    return HostActionResult(
        False, {"diagnostic": detail[-1200:], "recovery": f"{ERROR_CODE}: {RECOVERY}"}, ERROR_CODE
    )
