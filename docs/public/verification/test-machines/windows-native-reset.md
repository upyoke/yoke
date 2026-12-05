# Native Windows reset

<!-- yoke:breadcrumbs -->
[Getting started](../../index.md) > [Command and technical reference](../../guide/reference/index.md) > [Verification](../index.md) > [Machine QA](index.md) > Native Windows reset
<!-- /yoke:breadcrumbs -->

`yoke test-machine reset` restores the native Windows test profile from its
golden without clearing live sign-ins; see
[harness installation](windows-native-harnesses.md) for what goldens preserve.

## Processes reset stops

Before mirroring, reset stops the test user's processes that run from the
resettable profile or WindowsApps, checking ownership under that account. It
leaves processes in preserved directories running, except for the managed Codex
app-server and its updater in `.codex/packages/app-server-daemon`. Reset checks
their owner, session, executable and command line, stops them without
relaunching them, and preserves the installed package. Windows launches the Widgets
packages (`MicrosoftWindows.Client.WebExperience`, `Microsoft.WidgetsPlatformRuntime`,
and `Microsoft.StartExperiencesApp`) and the Microsoft Store package
(`Microsoft.WindowsStore`) on its own. Every process in these packages stays
running through reset because its state lives in preserved `AppData/Local/Packages`.
A failed SSH process
discovery names the session to check. Desktop-session stops relist until clear;
one still running at 20 seconds refuses `windows_reset_profile_process_running`
and names each survivor. A stop task that times out keeps
`windows_desktop_task_timeout` and records its task, phase, cleanup outcome
and whether cleanup was unresolved in `desktop_task`, without claiming any
process is running; any other stop failure refuses
`windows_reset_profile_process_stop_failed`. A failed machine retirement stays
separate in `machine_retirement`.
The SSH restore scans again before copying. If an app started a helper as it
exited (Cursor's `inno_updater.exe`), reset stops the desktop once more and
retries the restore once when that pass ended a process; a survivor still refuses.
Reset reports the stopped executables in `profile_processes_stopped` and never
reopens them; sign-ins survive in the preserved package containers, and a QA
mission opens the desktop apps it needs. For a sharing or memory-mapped-file
error under `.codex`, close Codex and retry the reset.

## Mirror and residue

Goldens hold no links (`/XJ`) and `/MIR` purges profile links the golden lacks,
so the mirror excludes Windows' own System-marked profile compatibility
junctions (`My Music`, `Application Data` and similar). After the mirror, reset
removes any other leftover link and records it as `stale_links_removed`. It then proves no uv-managed Python the
golden lacks remains under `AppData/Roaming/uv/python`, refusing with
`windows_reset_uv_state_left` and the path otherwise. A failed shell-preconfigured
console install keeps the last 40 lines of its stdout and stderr in `recovery`.
Reset also removes `AppData/Local/YokeQaMission` scratch that the running
execution does not own, so a mission aborted before walk-end leaves nothing
behind; a removal it cannot finish refuses `windows_reset_mission_scratch_left`.

Goldens hold no `.yoke-stage-*` folders or uv's `HKCU\Software\Python\Astral`
key. Capture refuses `windows_profile_not_pristine` while either exists; reset
removes both, keeping its own stage folder, and fails with that code and
`profile_residue` if either survives. For an older golden: reset, then recapture.

## Desktop left ready

After the console probe, reset clears shell UI that holds the test user's
foreground: when the foreground window belongs to `StartMenuExperienceHost`,
`SearchHost` or `ShellExperienceHost`, a hidden desktop task stops every one of
those processes in the session, because the open Start menu's search box belongs
to `SearchHost` while `StartMenuExperienceHost` draws the menu. Windows starts
them again. `shell_ui` records the foreground process, each stopped process with
whether it restarted, and the foreground afterwards. It sends no keys. A task that cannot answer refuses
`windows_reset_shell_ui_dismiss_failed`. Reset then runs the same terminal
bridge check as verify and reports ready only when it passes; otherwise it
exits with the bridge's error code, such as `windows_terminal_input_failed`,
its recovery in `recovery` and the checks in `terminal_bridge`. The check also
reads the console-return task, so on a lab provisioned before that task's
current version reset refuses `windows_console_task_stale`. Rerun provisioning
and reboot the host once, as [desktop provisioning](windows-desktop-provisioning.md)
describes, then reset.
Reset runs once and does not retry, so a failed bridge leaves the machine
needing repair.
