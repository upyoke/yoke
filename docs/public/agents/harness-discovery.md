# Native discovery and installed capabilities

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Agents](index.md) > Native discovery
<!-- /yoke:breadcrumbs -->

Yoke puts nothing in a project's instruction files. The `yoke` skill and the
named agents install once per machine
([Machine skills and agents](machine-skills-and-agents.md)), and the agent
rules, docs and harness manifests ship inside the installed engine. Every
session's orientation carries a `Yoke rules: read` line naming the installed
[agent rules](rules.md) file, and each harness adds the channels its native
trials proved.

| Harness | Yoke skill | Agent rules |
| --- | --- | --- |
| Codex CLI, desktop, editor | Native `~/.agents/skills/yoke` | Orientation pointer |
| Cursor Agent CLI, IDE | Native `~/.agents/skills/yoke` | Orientation pointer; the rules file is on the sandbox Read Allowlist |
| Claude Code CLI, desktop Code, editor | Real-folder copy in `~/.claude/skills/yoke` | Orientation pointer and `~/.claude/rules/yoke.md` |

The supported surface versions are declared in each harness manifest's
`session_control.surfaces`; `cli.discovery` declares the embedded
engine floor. Claude's desktop app version is not its embedded Code engine
version. Cowork is not a project-Code surface.

## Claude configuration

A project's own `AGENTS.md`, `CLAUDE.md` and Claude instruction settings
belong to the project; Yoke reads and writes none of them. Claude Code loads
`~/.claude/rules/yoke.md` in every project, child agents included, so the
agent rules reach Claude whatever the project's instruction files say. To
check, open `/memory` in a fresh session and confirm `~/.claude/rules/yoke.md`
is listed.

## Read installed capabilities

The engine's tree is the folder that holds `docs/public/agents/rules.md`, the
path in the session's `Yoke rules: read` line. Each harness manifest lives
beside it at `runtime/harness/<harness-dir>/manifest.json`:

```text
TREE/runtime/harness/codex/manifest.json
```

Directories are `claude`, `codex`, and `cursor`; `claude-code` uses `claude`.
`agent_wake` names wake support and its evidence, `session_control` names
message/launch routes, and `supports` names hook affordances. `unverified`
means the capability has no proof; it does not authorize guessing. Implement shared behavior
once behind its harness-neutral owner. Keep capability-specific branches thin, named and
co-located; record an explicit designed deferral for a missing primitive, and teach each
harness only the primitives it supports.
The manifests change only with an engine release; never edit them. A Yoke
source checkout reads its own `runtime/harness/<harness-dir>/manifest.json`.

## Install record and recovery

Project install keeps its record of what it seeded at
`<git common dir>/yoke/install-manifest.json`, shared by the main checkout and
every linked lane. The local `.yoke/install-pending.json` record marks an
unfinished install. Rerun `yoke project install` to complete it; preserve
that record until recovery. The record names the exact planned bytes of each
settings and seeded file, so a rerun clears the temp files a killed write left
behind. Seeded files and the install record use atomic replacement.

## Hook diagnostics

Hook infrastructure failures never hold `Stop`, `SessionStart` or
`SessionEnd`. They return allow with one short warning naming the failure
and its recovery. Repair machine configuration or connectivity before
resuming work. Tool and prompt hooks still refuse when scope or authority
cannot be resolved; identical failures show their full diagnosis once per
five minutes, then a short reference. Policy denials remain enforced.

The shared client boundary protects every supported harness and surface,
including resident and in-process evaluation. `stop_hook_active` on Claude
and Codex, or a positive Cursor `loop_count`, prevents another Stop hold.
Without that native signal, at most three consecutive identical Stop blocks
are allowed in five minutes; the next attempt allows Stop with
`hook_stop_block_limit`. A changed reason or expired window starts a new
count. Counters live in private machine-local `hook-safety/counters.json`,
independent of machine config and server telemetry. Unavailable counters
allow Stop with `hook_stop_safety_unavailable`; they never relax tool guards.
Cursor's declared Stop contract still returns `{}` without a follow-up;
its SessionEnd cannot continue the turn.

Human hook diagnostics begin with “yoke (<hook>): ” and name the recovery to
follow. Successful checks stay quiet. Orientation, instructions, continuations,
handoffs and recovery arrive through their normal hook events.
JSON replies, delivery markers and machine identifiers retain their wire form;
the shared context composer budgets the combined delivery for each harness.
Inspect hook configuration with `yoke hook --help`.

## Verify native discovery

Startup orientation uses one client composer, harness JSON envelope and combined
context budget. Codex delivers early on `SessionStart` when its startup payload
names a transcript (every start source without a path is suppressed before
relay and registration); Claude delivers on
`UserPromptSubmit`, and Cursor on `SessionStart`. A later Codex or Claude prompt,
or Cursor tool result, retries missing or unconfirmed orientation. A session's
project scope is fixed by its first registration. Claude Code reads hooks
installed mid-conversation and registers on the next prompt in the new project.
Codex and Cursor do not load hooks installed mid-conversation, so a session open
during the install never registers in the project. `yoke doctor run --session`
in the project folder fails `session-hook-registration`: with
`SESSION_HOOK_UNOBSERVED` when the session started without Yoke hooks, or with
`SESSION_HOOK_PROJECT_MISMATCH` when machine hooks had already registered it
with no project. Open a new session in the project folder; it registers on its
first prompt. Only actual emitted valid context arms the
existing delivered marker; registration success and composition do not.
A denied or interrupted emission remains eligible for recovery. Successful
emission stops repeat orientation while registration/backfill, model facts,
first-prompt telemetry and independently owned resume notices still run.

Install advice and command pointers stay in the shared orientation; Codex no
longer emits a separate command catalog on its first prompt. Registration
failures retain their named reason and recovery in the same budgeted envelope.
The delivered marker records the emitted UTF-8 body byte count and SHA-256;
it proves hook emission, not that an agent read it. If marker writes fail,
restore write access to the hook-markers directory or set `YOKE_SCRATCH_ROOT`
to a writable path, then retry a context-bearing hook. HTTPS skips server
lifecycle rendering; local lifecycle handlers share the client output path.

After setup, inspect the native skills menu in a new session: each native
Yoke entry should appear once. Select the installed `yoke` skill, which routes
to onboarding; there is no separate Yoke Onboard picker entry. Invoke
`/yoke onboard` in a new session. On Claude, `/memory` should list
`~/.claude/rules/yoke.md`. Directory counts alone do not prove native
discovery.

Official sources checked 2026-10-08:

- [Codex AGENTS discovery](https://learn.chatgpt.com/docs/agent-configuration/agents-md)
- [Codex skill discovery](https://learn.chatgpt.com/docs/build-skills)
- [Cursor rules](https://cursor.com/docs/rules)
- [Cursor skill directories](https://cursor.com/docs/skills)
- [Claude native AGENTS and configuration](https://code.claude.com/docs/en/memory)
- [Claude skill directories](https://code.claude.com/docs/en/skills)

## Harness setup and later installs

Run `yoke doctor run --only harness-setup --fix` to repair folder trust,
unattended permissions, machine-wide hooks (with Codex trust for Yoke's
machine handlers), the `yoke` skill and the named agents together.
Setup, project install, source launcher install and lane preparation
call the same idempotent reconcile. A relay for the default `~/.yoke` machine
home detects a newly present harness home and reconciles every registered
checkout and its Git-registered lanes. A relay for a custom `YOKE_MACHINE_HOME`
never changes harness settings: after installing a harness there, rerun Setup
or the doctor fix ([machine config](../cli/machine-config.md#machine-config)).
It never creates an absent harness home; CLI presence alone is not installation.
Malformed or unwritable files are preserved and named with recovery while
other facets continue. If folder trust fails for the lane being prepared,
preparation reports the affected harness and path and returns an error.
Repair the named file and rerun the same preparation command to reuse the
recorded lane. Read doctor without `--fix` to inspect without writing.
The relay's `harness-setup-reconcile.json` records successful fingerprints and
failed rows; failures retry after 15 minutes or immediately on another change.
Doctor includes that durable failure only while its own inspection still
finds a problem, so a relay pass that ran before an installer wrote project
files cannot fail setup's install health. It also reports a Codex home
without a CLI or desktop app, with instructions to remove an unintended home
or open Codex.

## Retired lane settings

Lane retirement removes path-owned state for that exact
retired lane in Claude Code, Codex and Cursor. Shared machine hooks, approval posture, live lanes and
settings outside managed roots stay in place. Each format uses the
same ownership selection and publishes config changes atomically.

To clean settings already left behind by deleted lanes:

```text
yoke harness lane-config sweep --dry-run
yoke harness lane-config sweep
```

The sweep uses registered checkout lane roots, including deploy worktrees.
Use repeatable `--managed-root PATH` for additional verified lane roots,
including installed checkouts no longer mapped on this machine, or for roots
reserved for QA fixtures Yoke creates. Ownership follows the path, with no ledger or new record store. Before changing a config it writes an exact timestamped
`CONFIG.yoke-backup-TIMESTAMP` beside it and reports before/after bytes.
Those counts describe exact UTF-8 file bytes, including existing CRLF endings.
Codex edits preserve unaffected bytes; JSON updates write LF endings on every OS.
Paths outside those roots stay untouched even when deleted. A malformed config, failed backup or write refuses
with `harness_lane_config_cleanup_failed` and the recovery command. Repair
the named file or permissions and rerun; successful files need no repeat work.
Project and machine uninstall keep their existing ownership boundaries.

## Unattended posture

Yoke must run before any project exists, so setup always configures every
installed harness for unattended commands. It replaces prompting permission
modes and preserves unrelated settings. `HC-harness-unattended-posture`
requires those unattended modes; a command allow entry does not satisfy it.
Repair with `yoke doctor run --only harness-setup --fix`.

The `yoke` skill and the named agents install once per machine; see [Machine skills and agents](machine-skills-and-agents.md).

## Guard scope

Register a managed checkout with `yoke project register <checkout> --project-id <id>`.
Its subdirectories and Git worktrees share that project; an unrelated Git
repository nested inside it does not. A machine connection or a folder named
`.yoke` alone does not make a checkout managed.

Outside managed projects, hooks apply machine safety rules: privacy-database
protection, literal search quoting and unmatched path globs. Setup installs
Yoke's hooks once per machine, into each existing harness home's user config
(the manifest's `machine_hooks` names the file and events). They wire every
event a project chain needs, so every checkout and lane runs every project
chain; project install writes no hooks. Where a project still holds its own Yoke hook entries,
the machine hooks step aside so one Yoke hook runs per event. Each project
session's orientation names the [agent rules](rules.md) file shipped with the
installed engine. Project rules
(such as main-commit and destructive-Git checks) apply inside managed projects.
Lane rules check the real lane and claim authority there, including on main.
Unregistered folders run machine checks and orientation locally, without any connection call
or server session. Explicit `YOKE_ENV` or Yoke launch context retains its selected connection.
All harnesses use the same applicability declarations.

`yoke hook evaluate PreToolUse --dry-run` shows the registered chain inventory;
it does not execute guards or prove a workspace is registered. A
`hook_guard_scope_missing` diagnostic names the undeclared guard; report it
with `yoke feedback --to yoke --category failed --evidence '<diagnostic>'`.
A `hook_scope_unavailable` diagnostic names the mapping or scope repair needed
before retrying. Required project messages and lifecycle delivery retain their
own handlers; guard scope does not redefine session lifecycle.

## What Yoke sends

In registered project folders, hooks send prompts, commands, paths and tool
facts to that project's own connection. Other folders send nothing: no HTTPS
request and no Postgres session row. Local orientation and the add-project
nudge still work; `yoke status` shows no hook session there. Commands requiring
a session refuse: open a session in the project folder, or run `yoke sessions begin`.

Run `yoke folder disable PATH` to skip all hook work for that folder and its
subfolders on this machine. This personal `~/.yoke/config.json` setting keeps
project registration and teammates unchanged. Cursor retains its allow envelope.
Status and doctor report the opt-out. `yoke folder enable PATH` removes it;
a disabled ancestor still applies. Typed commands keep normal connection selection.
