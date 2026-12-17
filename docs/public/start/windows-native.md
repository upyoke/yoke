# Yoke on native Windows

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Installation reference](index.md) > Native Windows
<!-- /yoke:breadcrumbs -->

Yoke runs natively on Windows 11 x64 in a normal user account. Yoke, your
checkouts and your agent tools all stay on Windows; WSL is not needed. Use
native Windows when WSL is blocked or you prefer Windows tools. Use
[Yoke on Windows (WSL)](windows-wsl.md) when you want Yoke and your agents
inside Linux, or to host a server. Keep the two installations separate.

This page states exactly what was tested. Anything not listed under
[What was tested](#what-was-tested) is untested, unsupported or a known
issue, as listed below.

## Install

Open Windows PowerShell in your own desktop session, not as administrator,
and run:

```powershell
irm https://upyoke.com/install.ps1 | iex
yoke setup
```

The installer installs `uv` when it is missing and runs Yoke on Python 3.12
through uv, installing it when uv finds none; your system Python is unchanged.
Rerun the installer, or run `yoke update`, to upgrade. When an agent runs the
installer without a terminal, it installs Yoke and prints
`Run yoke setup in a new terminal.`; the agent then runs `yoke setup --agent`
([Agent setup](agent-setup.md)).

- **Run it at the desktop, not over SSH.** OpenSSH sessions run under
  Windows Redirection Guard, which blocks uv's Python links; the installer
  refuses with `windows_untrusted_mount_point`. Over SSH, `yoke update` and
  setup's release follow rerun the installer as a one-time task in the
  signed-in desktop user's session. With nobody signed in they refuse with
  `windows_scheduled_install_failed`: sign in at the desktop, run
  `yoke update --version VERSION` in PowerShell, then rerun setup.
- **Constrained PowerShell** refuses before installing and prints a
  download-to-file route that does not use `iex`.
- **Git for Windows** is needed for projects, repositories, hooks that use
  Git, agent tools and GitHub. Setup warns and gives install advice when Git
  is missing.
- Keep the checkout and Yoke's home on a local NTFS drive. Paths longer than
  the Windows path limit refuse with the `LongPathsEnabled` recovery.

Install agent CLIs from their vendors as your normal user:
[Claude Code](https://code.claude.com/docs/en/setup),
[Codex on Windows](https://developers.openai.com/codex/windows/) and
[Cursor CLI](https://cursor.com/docs/cli/installation). Desktop apps come
from their public downloads.

## Shells

`yoke` is installed as `yoke.cmd` beside an extensionless shim for Git Bash.
It returns the command's own exit code, so PowerShell's `$LASTEXITCODE` and
cmd's `%ERRORLEVEL%` see failures.

PowerShell can drop the inner quotes of inline JSON passed to `yoke.cmd`.
Save the JSON with `$json | Out-File -Encoding utf8 d.json` and pass
`'@d.json'` to `--declarations-json`, `--step-json` or
`qa artifact add --metadata`.

For captured output, run `chcp 65001` in cmd or
`[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()` in
PowerShell. In Windows PowerShell 5.1, save text with `Out-File -Encoding utf8`.

## What was tested

Each line below passed on native Windows on the machines under
[Tested machines](#tested-machines).

**Modes.** All three modes ran natively as a client:

- **This machine:** a local universe, including install, Setup, the local
  database across SSH commands and stop, and uninstall (see
  [Uninstall](#uninstall) for its limits).
- **upyoke.com:** install, browser machine approval, Setup Review and Apply,
  browser identity verify and uninstall.
- **A team server:** a server running in WSL2 on another Windows machine
  (init, first admin, restart after reboot, paired upgrade, backup, restore and
  teardown), with a native client's Setup, browser verify, `yoke ui` and
  uninstall. Hosting a server from native Windows is refused; see
  [Hosting](#hosting).

**Agent CLIs.**

| Tool | Tested on native Windows |
|---|---|
| Claude Code CLI | Items, claims, lanes, watch, `yoke ui` and messages (local); claim, lane and relay launch (upyoke.com); relay wake on the same session (upyoke.com); first hook registers the session and shows Orientation, cold and again after 11 minutes idle (local) |
| Codex CLI | Relay launch follows its mandate (local and team server); relay launch and wake (upyoke.com); wake and resume (team server); a session opened directly registers on its first tool (upyoke.com); same-session wake after a reboot (local); hook trust and session registration, not guard enforcement, with both `C:` and `c:` drive spellings |
| Cursor CLI | Relay launch binds its session (upyoke.com and team server); claim, lane and cleanup (local) |

**Desktop apps and VS Code extensions.**

| Surface | Tested on native Windows |
|---|---|
| Claude Desktop | Workflow (local); identity, claim, lane and acknowledgment (upyoke.com) |
| Codex in the ChatGPT desktop app | Workflow (local and upyoke.com); Orientation before the first reply (upyoke.com, hook evaluator already running); **Full access** mode only |
| Cursor Desktop | Workflow and first-prompt Orientation (local); identity, claim, acknowledgment, a real lane and first-prompt Orientation (upyoke.com). Orientation was shown with the hook evaluator already running |
| Claude Code for VS Code | Identity, item, claim, lane, cleanup and acknowledgment (local and upyoke.com) |
| Codex for VS Code | The same operations, with Orientation (local and upyoke.com, hook evaluator already running); **Full access** mode only |

Setup keeps an existing private Cursor configuration, and the machine hook
registers Claude and Cursor desktop sessions.

**Updates, sign-out and reboot.** Relay tasks stop at sign-out and start at
the next login after a reboot. `yoke connect` installs the relay as a Task
Scheduler task. The relay restarts into a newly installed release, and Setup's
Apply follows a served release that moved during Setup.

**Shells.** In hidden desktop shells without profiles, `yoke` exited 0 and 2
as expected in Windows PowerShell 5.1 (effective Unrestricted; process
Restricted and AllSigned), in cmd (the file that ran was inferred to be
`yoke.cmd`) and in Git Bash (the extensionless shim).

**Other.**

- Without Git or Python on `PATH`: install, machine-only Setup, `yoke status`,
  `yoke --version` and `yoke projects list` worked; uv installed its own Python.
  This checked only those processes' `PATH`; Git or Python may still have been
  installed. Setup and first use ran over SSH.
- Under code page 437, `--version` and `--help` exited 0 and captured help was
  UTF-8.
- A 293-character path refused with its recovery and created nothing (the
  preflight check only).
- A busy dashboard port refused with `--port` advice.
- From an administrator shell, `yoke --version` ran.
- `yoke update --check` worked with `HTTPS_PROXY` set for that one process,
  using a local universe.
- A universe moved from Windows to macOS and back.

### Uninstall

Uninstall reported no failures in each mode, and the leftovers it listed were
absent. This is not a claim of full removal or of unchanged app settings: it
keeps uv, uv's `PATH` entry and the machine record.

## Tested machines

- Windows 11 Enterprise x64, build 26200, in a standard (non-administrator)
  user account, with WSL absent.
- Agent tools from their vendors' public installers, including Codex CLI
  0.171 to 0.174, VS Code 1.148, Cursor 3.30 and the Claude desktop app 6.28.
- Yoke releases from late November 2026 through 0.2.0.202612150015. Each
  result applies to the release it ran on.

Other Windows editions and builds, and Windows on ARM, are untested.

## Untested

These have no pass or fail on native Windows. Yoke makes no support claim for
them:

- PowerShell 7.
- Two people using Yoke on one PC, and installing as a second user.
- AppLocker and other application-control policies, and a restricted Task
  Scheduler.
- Setup as administrator, real UAC prompts, administrator use on Windows 11
  and repairing installs affected by an administrator install. Installing or
  updating as administrator, then using Yoke as a normal user, has a CI check
  on Windows Server only; it is untested on Windows 11.
- Display of text in a non-UTF-8 code page; retrying the dashboard on another
  port.
- Projects, repositories, hooks that use Git, agent tools and GitHub without
  Git for Windows; installing without the uv-supplied Python.
- Proxies, apart from the single `yoke update --check` result above: the
  signed-in request to app.upyoke.com, other commands, the installer, uv, Git,
  the relay, `NO_PROXY`, proxy sign-in and per-user proxy settings.
- On a team server, Claude Code CLI relay wake.
- Cursor CLI's full guarded workflow (local).
- Running commands across two updates in a row from an older release.
- Desktop apps: first run and first sign-in, Codex's **Ask for approval**
  mode, the first hook while Yoke's hook evaluator is not yet running, and
  relaunching a vendor app after Yoke's uninstall restores its settings.
- Windows editions and builds other than those under
  [Tested machines](#tested-machines), and Windows on ARM.

## Unsupported

- **A whole-PC (system) proxy,** including one that uses a company's own root
  certificate, isn't supported. Environment-variable proxies are a separate
  case; see [Untested](#untested).
- **Hosting a server from native Windows.** See [Hosting](#hosting).

## Hook timing

Provisional, pending current timing results: each hook takes longer on the
client on Windows than on macOS and Linux, so agents can pause before each
tool call. A hook that runs out of time warns that Yoke's guard rules weren't
enforced instead of blocking your agent.

## Known issues

- On a team server, a Claude Code CLI relay check failed: a completed tool
  was marked abandoned. A fix shipped and is not yet retested.
- Every Codex CLI hook can run twice; a Codex session can read as working
  after it exits; the reported Codex version can be wrong.
- Setup's finish screen can report a full apply after
  `harness_file_install_failed`.

## Known Cursor issues on Windows

- Cursor runs a project's POSIX hook files under PowerShell, where
  `/bin/sh` fails. Yoke's machine-wide hook still receives Cursor's events;
  Claude runs the same project hooks through Git Bash when Git for Windows is
  installed.
- Cursor Desktop sessions can't yet receive Yoke messages from other sessions.
- Cursor Desktop ships no agent CLI; install the Cursor CLI separately.

## Hosting

`yoke self-host init`, `upgrade`, `import` and `teardown`, and Setup's
**Host a server here**, refuse on native Windows before writing anything. To
host a server on a Windows PC, run it in WSL2: follow
[Hosting a server requires WSL2](windows-wsl.md#hosting-a-server-requires-wsl2).

## Related

- [Install](install.md)
- [Yoke on Windows (WSL)](windows-wsl.md)
- [Agent setup](agent-setup.md)
- [Remove Yoke](uninstall.md)
