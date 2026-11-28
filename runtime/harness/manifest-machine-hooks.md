# Harness manifest: machine hooks

The `machine_hooks` object of [`manifest.json`](manifest-schema.md) is rendered
from `yoke_contracts.harness_machine_hooks.HARNESS_MACHINE_HOOKS`. It names
where the harness reads user-level hooks and which events Yoke installs there.
Yoke installs its hooks once per machine: each set equals the harness's
project hook set, so every session runs the same chains in a checkout, in its
linked lanes (which carry no untracked project files) and outside any
project, where only the machine-scope guards apply. Claude Code matches every
tool, both shell tools included (see `shell_tools` in the schema).

Setup and project install or refresh write these entries; every Yoke hook
re-checks its own harness's file and rewrites it only when it differs;
`yoke uninstall` removes them; `yoke doctor` reports their state as
`HC-machine-hooks`. A harness whose home folder is absent is not installed
here: nothing is written and the result names `<harness>_not_installed`.

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the fact. |
| `user_config_path` | string | The user-level hooks file, as written to a person. |
| `home_env` | string \| null | Environment variable that overrides the harness home (`CODEX_HOME`), or null. |
| `config_owner` | string | `YOKE_HOOK_CONFIG_OWNER` value every installed command carries. |
| `project_configs` | array | Project-relative configs whose Yoke entries make the user-level hook step aside. |
| `project_config_in_ancestors` | boolean | `true` reads project configs in each folder from the session folder up to the repository root; `false` reads only the folder the harness opened. |
| `events` | array | `{native_event, verb, matcher?}` entries installed in the user config. |
| `trust` | string | `none`, or `codex_trusted_hash` when the harness runs a hooks file only after trusting each handler. |
| `hook_timeout_seconds` | integer | Seconds the harness lets one hook command run: the `timeout` Yoke writes (Cursor), or the harness default when Yoke writes none (Claude Code, Codex). The hook budget stays below the shortest of these. |
| `rules_channels` | array | Where the agent-rules pointer reaches sessions: `orientation` (every harness), `personal_rules_file` (Claude Code), `sandbox_read_allowlist` (Cursor). See [Rules pointer](#rules-pointer). |
| `deferrals` | array | Events the harness offers that the set leaves out on purpose, each with its reason. |

## Rules pointer

The judgment rules ship with the engine at `docs/public/agents/rules.md` in the
install-bundle tree (`yoke_contracts.agent_rules_pointer.shipped_rules_path`).
Project orientation carries one `Yoke rules:` line naming that absolute file
and telling the agent to give the path to every child agent; it is reserved
above the 1,200-byte orientation budget and repeats on resume and compaction
with the orientation. The installer and every hook's self-heal keep each
harness's other channel current, because the path changes when a release
updates; the harness settings ledger records each write for uninstall, and
doctor reports a stale one.

- `personal_rules_file`: Claude Code loads `~/.claude/rules/yoke.md` at launch
  in every project, child agents included. Yoke writes that file whole and
  never overwrites one it did not record.
- `sandbox_read_allowlist`: with a `workspace` Read boundary, Cursor reads the
  file only from its Read Allowlist. A file-owned list replaces the in-app one,
  so Yoke adds the path only to an `additionalReadPaths` list already kept in
  `~/.cursor/sandbox.json`, and adds `yoke` only to a `terminalAllowlist`
  already kept in `~/.cursor/permissions.json`; it never creates either list.

## Step-aside rule

`yoke hook evaluate` reads `config_owner` before evaluating anything. When the
harness's project config for the session folder holds any non-machine-wide
`yoke hook evaluate <Verb>` entry for the same native event, the user-level
invocation exits as a no-op, for tool events too. Exactly one Yoke evaluation
then runs per native event, so composed context is delivered once. A project
file the harness would reject owns nothing, and neither does an entry whose
command that harness cannot start on this machine (doctor's
`hook_command_unstartable` check): the user-level hook then keeps the event.
On native Windows a `/bin/sh` project command starts only for a harness whose
`windows_hook_shell` is `git-bash` (Claude Code) and only when Git for Windows
is installed; under Cursor's PowerShell it cannot start.

Cursor also fires imported Claude hook configs, including the user-level
`~/.claude/settings.json`. The imported user-level Claude hook steps aside on
any event Cursor's own project or user config owns, tool events included,
because Cursor fires both (measured on cursor-agent 2026.10.16-e3cb207). An
imported project-level Claude hook steps aside only on the events Cursor fires
on both configs.

## Trust and failures

Codex trust covers only the handlers Yoke wrote; a person's own handlers keep
their trust standing, and Yoke's entries go last so those positions never
move. Trust is keyed by the hooks file under its resolved folder, because
Codex resolves a symlinked home before matching it (codex-cli 0.161.0).
Codex runs hooks only with `[features] hooks = true` in its `config.toml`. A user config that is not valid hook JSON is never overwritten: setup
and doctor name `machine_hooks_config_malformed`, the path, and the recovery
(fix or move the file, then run `yoke setup` again).

Folder policy runs before deduplication, resident dispatch or self-heal.
`yoke folder disable PATH` skips all hook work for that physical folder and
subfolders on this machine; enable removes the exact opt-out. Unregistered
folders run only machine guards and local orientation, with no transport or
completion telemetry. Explicit connection or launch context retains routing.
See [What Yoke sends](../../docs/public/agents/harness-discovery.md#what-yoke-sends).
