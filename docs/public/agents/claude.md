# Claude Code

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Agents](index.md) > Claude Code
<!-- /yoke:breadcrumbs -->

Yoke supports Claude Code CLI, desktop Code, and the editor surface. Setup
installs the `yoke` skill and the named agents once per machine under
`~/.claude`; see [Machine skills and agents](machine-skills-and-agents.md). See
[Native discovery](harness-discovery.md) for the supported engine floor and
configuration checks.

## Start work

Open a session in the project folder and run `/yoke onboard` after setup.
Use `/yoke steer` next to review direction and staff work. The
[command reference](commands.md) lists the other Yoke skills.

Run `yoke doctor run --session` to check this session's registration,
Claude sign-in, and permission to run Yoke commands. Follow its named recovery.
Claude can load hooks installed during a conversation on the next prompt;
the readiness check tells you whether a new session is needed.

## Sign-in and discovery

The CLI's own authentication is separate from Yoke sign-in. Check it with
`claude auth status --json`; use `claude auth login` when signed out.
Setup can find Claude's bundled CLI even when it is absent from PATH.

Setup writes `~/.claude/rules/yoke.md`, a pointer to the shipped
[agent rules](rules.md) that Claude loads in every project, child agents
included. Project install, and `yoke dev setup` in a Yoke source checkout,
seed Yoke's tool permissions, status line and auto-memory default in the
checkout's excluded `.claude/settings.local.json`.
They set the status line and auto-memory only when neither that file nor your
team's `.claude/settings.json` sets them. A native Windows lane gets its own
copy of that file, because Claude there does not read the checkout's.

Yoke writes nothing to the project's `AGENTS.md` or `CLAUDE.md`; the
[discovery guide](harness-discovery.md#claude-configuration) explains how to
check that the rules pointer loads.

## Messages and launches

Hooks deliver orientation and messages through the shared Yoke engine.
Supported launch, resume, and wake behavior varies by surface: the installed
Claude manifest ([installed capabilities](harness-discovery.md#read-installed-capabilities))
owns those capabilities. CLI worker
launches use the CLI surface; desktop chats require operator-driven re-entry.
See [Sessions](../sessions/index.md).

## Long commands and waits

Run `yoke watch <wrapper> --print-streaming-pair ...` first, then run the
command it prints. `background-wake` arms the command and a Monitor tail;
`in-turn` runs foreground Bash with the printed timeout. `yoke watch --help`
lists the wrappers. Main sessions and subagents follow different steps; if
you are unsure which you are, follow the subagent steps. A yielded watch's exit 75 reaches the agent as a failed tool call.
Run the printed resume line in the same turn.

- An `in-turn` `ci-run`, `qa-case` or `qa-plan` watch exits 75 when a Fleet
  message waits: `ci-run` at any time, `qa-case` only while it polls CI,
  `qa-plan` only between cases. The exit makes the call a failed tool call,
  and its `PostToolUseFailure` hook delivers the message. On exit 75, act on
  the delivered message in this turn, then run the printed resume line; do
  not end your turn.
- A Monitor defaults to five minutes. It is capped at thirty minutes in
  interactive sessions and ten in headless `-p` runs (`agent_wake` in the
  manifest). When it expires, re-arm the same tail: the command is still
  running, so never start it again beside itself.
- Relay launches set `BASH_DEFAULT_TIMEOUT_MS` and `BASH_MAX_TIMEOUT_MS` before
  Claude starts (`cli.launch_environment` in the manifest), and subagents
  inherit them. Exporting them inside Bash is too late: relaunch instead.
- An announced QA-wait cadence means silence past it is a stuck run; the
  deadline still ends the wait. With no wrapper, Monitor a filter over the
  captured progress and failures, read it at most once a minute, and file a
  note about the missing wrapper.
- Stop only a local check that has run past about one minute: stop it cleanly,
  keep its partial capture, commit and let CI run it. Never stop a CI watcher.
- Never wait in a shell loop that sleeps around `gh` or a Yoke read; the
  polling lint refuses it. To wait for messages or a state change, run
  `yoke sessions touch --mode parked --reason <why>` and end the turn.
- In a relay-launched session, `ScheduleWakeup` is refused because its timer
  keeps the process alive and holds your messages. Use
  `yoke sessions wake schedule --at INSTANT --reason TEXT`, then park and end
  the turn.
- To keep a claim through a stop, arm the Monitor first, then run
  `yoke sessions touch --mode parked --reason claim` as the turn's last action.
- A subagent runs foreground Bash through to the end. It never uses background
  Bash, Monitor or `ScheduleWakeup`; if the launch settings are missing, it asks
  its parent to relaunch.

## Hooks and session recovery

- Every `settings.json` hook entry uses the nested `{hooks: [{type, command}]}`
  form; one flat entry turns off all hooks. Check with
  `yoke watch doctor -- --only project-hook-config-validity` and repair the
  whole file, not one entry.
- A passing SessionEnd (sleep, reload, disconnect) releases no claims; your next
  hook event brings the session back. If your claims did not come back, run
  `yoke claims work acquire --item PREFIX-N --reason session-reactivation-recovery`.
- Stopping a session needs authority: `yoke sessions terminate SESSION-ID
  --reason R`. Keep a session with no claim alive with
  `yoke sessions keepalive hold`.
- Read evidence for this session's current episode only with
  `yoke events query --session SESSION-ID --current-episode`. A nonzero
  `elided_prior_episode_rows` means read again without the flag; it does not
  mean the events are absent.
