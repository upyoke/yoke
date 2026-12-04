# Harness Manifest Schema

*Yoke-owned schema for harness capability manifests. Claude, Codex, and Cursor carry Yoke-shaped manifests in this single shared schema. This file is the canonical contract.*

The harness manifest IS the substrate capability contract Yoke refers to as `harness_contract` in operator orientation and packet docs. It declares hooks, env / session identity, cwd binding, adapter render format, supported commands, disabled paths, and known parity limits. `harness_contract` is deliberately distinct from the LLM-facing `schema_api_context` packet roles (`main_agent`, `architect_agent`, `engineer_agent`, `tester_agent`, `simulator_agent`, `boss_agent`) — the two layers never overlap, and the renderer does not produce a packet body for `harness_contract`. Adding a new harness adapter means writing or updating its manifest under this schema, not adding a new `schema_api_context` role.

The harness manifest is a JSON document at `runtime/harness/{harness_id}/manifest.json` that declares one harness's identity, runtime requirements, bootstrap mechanisms, supported affordances, telemetry posture, fallback behavior, and canonical-agents posture. Yoke core reads it to derive supported paths, check version floors at runtime, and surface drift through doctor checks.

Today, three manifests exist in this schema:

- `runtime/harness/claude/manifest.json`
- `runtime/harness/codex/manifest.json`
- `runtime/harness/cursor/manifest.json`

The schema below is the only canonical source. Renderers, drift checks, and runtime consumers read against these field names; manifest authors write against them.

## Top-level fields

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `_generated` | string | Yes | Generated-file marker written by the substrate renderer. Names the renderer (`yoke_core.domain.agents_render`) and the Python source dict the file was rendered from (`yoke_core.domain.agents_render_manifests.CLAUDE_MANIFEST` / `CODEX_MANIFEST` / `CURSOR_MANIFEST`). Its presence flags the file as machine-generated — do not hand-edit. |
| `harness_id` | string | Yes | Stable harness family identifier (e.g., `claude-code`, `codex`). Must match the directory name under `runtime/harness/`. |
| `cli` | object | Yes | Native command identity and discovery facts shared by PATH repair, relay probes, and launch resolution. See [Native CLI](#native-cli). |
| `runtime_minimums` | object | Yes | Minimum runtime versions for each operating mode. See [Runtime minimums](#runtime-minimums). |
| `bootstrap` | object | Yes | Bootstrap mechanism configuration. See [Bootstrap](#bootstrap). |
| `identity` | object | Yes | Session-identity sources for `executor`, `provider`, `model`, `workspace`. See [Identity](#identity). |
| `supports` | object | Yes | Affordance and command-source posture. See [Supports](#supports). |
| `session_control` | object | Yes | Versioned per-surface facts used to compute session messaging and launch routes. See [Session control](#session-control). |
| `agent_wake` | object | Yes | Whether the harness can resume an idle model turn, by which primitive, and on what evidence. See [Agent wake](#agent-wake). |
| `parallel_subagents` | object | Yes | Whether the harness runs several sub-agents at once, by which primitive, and on what evidence. See [Parallel sub-agents](manifest-parallel-subagents.md). |
| `global_skill` | object | Yes | Where the harness discovers the user-level `yoke-global` skill and how Yoke places it there. See [Global skill](manifest-global-skill.md). |
| `personal_agents` | object | Yes | Where the harness discovers Yoke's named agents and the `yoke` skill once per machine, and whether it dispatches them. See [Personal agents](manifest-personal-agents.md). |
| `turn_record` | object | Yes | Whether the harness leaves a readable record of how its last turn ended. See [Turn record](#turn-record). |
| `session_transcripts` | object | Yes | Where the harness keeps local session transcripts and how one is tied to a checkout. See [Session transcripts](#session-transcripts). |
| `machine_hooks` | object | Yes | Where the harness reads user-level hooks, which events Yoke installs there, and whether they need trust. See [Machine hooks](manifest-machine-hooks.md). |
| `session_permission_posture` | object | Claude only | The session mode `yoke doctor run --session` requires, the user setting that starts sessions in it, values Claude Code substitutes for that setting, and the recovery each surface can reach. See [Session permission posture](manifest-session-permission-posture.md). |
| `shell_tools` | object | Yes | `tools` maps each native shell tool name (`(shell gate)` for a gate event without one) to the shell it runs: `bash`, `powershell`, or `os_default` (PowerShell on Windows, Bash elsewhere). Rendered from `yoke_contracts.harness_shell_tools`. An explicit payload `shell` (including `tool_input.shell`) selects its tokenizer before the declared default; `tool_input.shell` takes precedence over the top-level field. The hook client stamps the resolved kind on the payload as `yoke_shell_kind`; the evaluating side then runs every shell tool on the `Bash` chain, and guards parse with that shell's tokenizer, and rules that cover only Bash (`yoke_contracts.hook_runner.guard_shells`) skip PowerShell commands. |
| `worktree_hook_enablement` | object | Yes | Operations that make the harness hook chain live and workspace-bound in linked worktree lanes. See [Worktree hook enablement](#worktree-hook-enablement). |
| `telemetry` | object | Yes | Telemetry source posture. See [Telemetry](#telemetry). |
| `fallback` | object | Yes | Behavior when affordances or paths are unsupported. See [Fallback](#fallback). |
| `canonical_agents` | object | Yes | Canonical-agent body sourcing posture. See [Canonical agents](#canonical-agents). |

All top-level fields are required for every harness manifest except `session_permission_posture`, which only Claude declares: the other harnesses' session checks read their own turn records or config. Optional structure lives inside individual fields.

## Native CLI

See [Native CLI launch and discovery](manifest-native-cli.md).

## Runtime minimums

Object whose keys name operating modes and whose values are human-readable version strings (free-form). Today's modes:

| Key | Meaning |
|-----|---------|
| `wrapper_only` | Floor for the no-hook baseline path (correctness comes from Yoke core). |
| `hook_enhanced` | Floor for the optional hook-enhanced path (Pre/Post tool use, deny narratives, normalized tool events). |
| `tested_locally` | Latest version the operator has personally smoke-tested. Advisory; not a runtime gate. |

Doctor checks read `hook_enhanced` to enforce that the operator's installed harness build meets the declared floor. The floor must match the build that the matching deny smoke (e.g., Codex `apply_patch` deny smoke) has been verified against on the operator's machine.

## Bootstrap

| Key | Type | Description |
|-----|------|-------------|
| `spec_path` | string | Repo-relative path to the neutral bootstrap spec (`runtime/harness/bootstrap-spec.json`). |
| `mechanisms` | list[string] | Ordered list of bootstrap mechanisms the harness uses (e.g., `wrapper_command`, `optional_session_start_hook`, `harness_native_config`). |

The bootstrap spec is harness-neutral; the manifest names which delivery mechanisms the harness uses to load it.

## Identity

| Key | Type | Description |
|-----|------|-------------|
| `executor` | string | Stable harness executor identity used by Yoke core (e.g., `claude-code`, `codex`). |
| `provider_source` | string | Where the model provider value comes from (`runtime`, `harness_config`, `payload`). |
| `model_source` | string | Where the model identifier comes from (`runtime`, `harness_config`, `payload_thread_metadata`). |
| `workspace_source` | string | How the workspace path is resolved (`payload_cwd_then_git_root`, `payload_workspace_roots_then_cwd`, `git_root`). Session registration stores this path, and a launch binds its native by it. |
| `command_workdir_source` | string | Where one shell command's execution directory comes from, rendered from `yoke_contracts.harness_command_workdir` (`payload_cwd`, `payload_working_directory`, `rollout_exec_command_workdir`). The hook client reads it to stamp `tool_input.workdir` before any local or relayed evaluation; `rollout_exec_command_workdir` is recovered from the session rollout at `transcript_path`, which only the client machine can read. Write guards resolve relative and computed destinations against it, moved by each `cd` that runs before the destination's own command. |

## Supports

| Key | Type | Description |
|-----|------|-------------|
| `command_source` | string | Where the command/path truth lives (`shared_yoke_registry`). The manifest never copies command lists. |
| `disabled_entrypoints` | list[string] | Top-level operator commands the harness explicitly cannot run (substrate limitation). Empty when no limitation applies. |
| `disabled_downstream_paths` | list[string] | Downstream paths the harness explicitly cannot run. Empty when no limitation applies. |
| `optional_local_affordances` | list[string] | Tool-neutral hook affordances the harness optionally exposes when the runtime floor is met. Canonical names: `session_start_hook`, `user_prompt_submit_hook`, `pre_tool_use_hook`, `post_tool_use_hook`, `stop_hook`. |

The affordance list is **tool-neutral**. Names like `bash_pre_tool_hook` or `bash_post_tool_hook` are obsolete — the universal hook ordering and policy pipeline matches across `Bash`, `Edit`, `Write`, and `apply_patch`, and the manifest must not encode a tool-specific shape.

## Session control

The object is rendered from
`yoke_contracts.session_control.SESSION_SURFACE_CAPABILITIES`; manifests do
not author a second capability matrix.

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the facts. |
| `surfaces` | object | Closed mapping for only this harness family's known surfaces. |
| `inline_context_source` | string | Canonical Python contract for the inline hook-context ceiling. |
| `inline_context_bytes` | integer | That ceiling in bytes; runtime composition reads the Python contract, not this JSON. |
| `launch_model_selection` | object | Accepted model knobs, exact native CLI encodings, and the resume selection mode, projected from the shared model-selection contract. |

A surface may declare `windows_orientation_event` with the native Windows
startup orientation channel. Cursor Desktop uses `UserPromptSubmit` so
orientation can reach the first prompt during asynchronous session creation.
`SessionStart` still registers the session, and `PostToolUse` can recover a
missed orientation.

Each surface value carries `minimum_version`, `inject_events`, `create`,
`message_active`, `message_idle`, `message_stopped`,
`stop_denial_continuation`, `relay_stop_denial_continuation`,
`liveness_process_names`, `wake_authority`, and `turn_end_event`. Route and Stop continuation
fields use the closed interface vocabulary
`supported | private | none`. `wake_authority` uses the closed vocabulary
`native | operator` and names who may resume a session on this surface.
`native` lets Yoke drive the harness's own resume; `operator` means native
resume is unsupported and only the person sitting in front of the window may
wake it, because resuming an open desktop conversation headlessly forks the
transcript they are reading. Every desktop surface declares `operator`, and
the wake path reads this field rather than inferring the stance from a route:
no version and no same-machine peer binary opens a wake route for such a
surface, `yoke session-control session wake` refuses it with that guidance,
and its pending message is delivered by hook injection the moment its
operator types. A create-capable surface may also declare
`native_create_timeout_seconds`, the soft bound after which a still-live
native is reported as slow and continues under the launch deadline rather
than being killed or classified as failed. `stop_denial_continuation` says
whether a denied
Stop is proven to resume the same model turn; a policy that needs continuation
must allow and durably defer work when this field is `none`.
`relay_stop_denial_continuation` applies the same proof specifically to a
session correlated with a Yoke relay launch. The Stop gate requires both facts
to be `supported` for a relay worker, because a surface that honors a block
when a person is watching may still end the turn under its own headless
launch command. Both facts are proof, never inference: a surface whose
headless continuation nobody has observed declares `none`; its relay worker
stops and is woken through the stopped-session route; a canary on it — not the shape of its
transport — that moves it to `supported`
([why](../../docs/archive/decisions/headless-stop-continuation-is-observed-not-inferred.md)).
`turn_end_event` is `Stop | SessionEnd` and names the hook that ends a turn on
the surface. `Stop` is the normal case. `SessionEnd` declares a native that
fires no turn-end hook at all, so its process exit is the turn end: Cursor's
print mode (every relay launch and resume) fires `sessionEnd` with
`reason: completed` and never fires `stop`. The SessionEnd chain runs the
promised-work gate for such a surface, and the relay client attaches its
turn-end evidence there, so the Stop-chain deferral record is still written;
a SessionEnd can never continue a turn, so the gate only records there and
never holds.
`liveness_process_names` is a list of process basenames the surface permits as
liveness-only anchors. These anchors can prove a registered session's process
dead but never participate in ambient session identity, and shared-pid
contention remains unusable. Private routes fail closed unless the observed
executor version exactly satisfies their pinned adapter contract.
`inject_events` names the model-visible hook events that can lease and render a
pending message; it is independent of native wake/create support.
`failed_tool_event` names the hook event a tool call fires when it exits
non-zero. It is listed only where it differs from the default,
`PostToolUseFailure` (Claude and Cursor); Codex lists `PostToolUse`. An
in-turn watch yields to waiting messages by exiting 75, so it yields only where
this event is also in `inject_events`. Cursor documents no model context for
`postToolUseFailure`, so its watches never yield.

`inline_context_source` and `inline_context_bytes` are rendered from
`yoke_contracts.hook_inline_context`. Runtime composition reads that Python
contract, not this JSON. The integer is the harness's inline
`additionalContext` (or Cursor `additional_context`) ceiling: composed hook
context is capped there so a vendor persist-to-file preview cannot hide a
Fleet delivery behind a hint. Codex's value is the vendor
`additionalContextLimit` default; Claude Code and Cursor use the shared
envelope ceiling.

`launch_model_selection` names its `surface`, accepted reasoning efforts and
context windows, and the native encoding for each knob. An encoding of `null`
means the surface cannot express that knob; preview refuses it instead of
dropping it.

Cursor's context windows are model-specific, so its surface-wide list is
empty. Its encoding names the advertised native variant: preview resolves
effort to a published selector and requires the exact variant's native label
to name any requested window. A repeated matching effort is encoded once;
conflicting efforts and unadvertised combinations refuse before spawning.
Native display labels establish selectable options, never served-session
context attestation. Missing context remains unknown.

It names no model tokens. `model_discovery` names `cursor-agent --list-models`,
`codex app-server model/list`, or `none`. `model_catalog` is `native_cli` for
observed selectors, `researched` for Claude's published catalog model ids and
efforts, or `unobserved` for a surface without a selection source.
`model_providers` restricts Claude to Anthropic and Codex to OpenAI; null leaves
provider selection to the native listing. Native observations ride the relay
heartbeat. Catalog selection uses the control plane's active catalog revision
and never interprets a missing listing adapter as empty Claude quota.

Its `resume_selection` is `native` when the CLI restores the conversation's
selection, `explicit` when the relay must replay current session facts, and
`null` when no resume model contract is declared. Claude CLI uses native
restoration; Codex CLI and Cursor CLI use explicit replay. Desktop surfaces
remain governed by their operator-owned wake authority.

## Agent wake

The object is rendered from
`yoke_contracts.harness_wake_capability.HARNESS_WAKE_CAPABILITIES`. It is the
single authority for what a harness can do with an out-of-band wake; no
document, skill, agent body, or rules file states one of these facts on its
own. Teaching surfaces that show the capability to a reader render it through
`yoke_core.tools.render_harness_capability_inline`, and a surface that only
explains a consequence names the field it depends on.

An **idle wake** resumes a model turn *after* that turn has ended — the
property that decides whether a session can arm a background watcher and be
woken per match, or must keep the turn alive and poll. A **timer wake** is the
same resumption the session schedules for itself.

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the facts. |
| `idle_wake` | string | `supported` \| `none` \| `unverified`. |
| `idle_wake_mechanism` | string | Named primitive that performs the idle wake (for example, `Monitor`, `notify_on_output`). Empty when the class is not `supported`. |
| `timer_wake` | string | `supported` \| `none` \| `unverified`. |
| `timer_wake_mechanism` | string | Named primitive that performs the timer wake. Empty when the class is not `supported`. |
| `verified_on_surface` | string | Session surface the probe ran against. Empty when unverified. |
| `evidence` | string | How the answer was established — what was measured, and what the measurement showed. |
| `idle_wake_subscription_limits_seconds` | object | Per-mode caps (`interactive`, `headless`), in seconds or `null` when no cap is established. Re-arm the same tail on expiry; never relaunch the wrapper. |
| `idle_wake_default_timeout_seconds` | integer \| null | Default subscription duration when the arming timeout is omitted. |
| `idle_wake_deadline_parameter` | string | Arming parameter that sets the subscription deadline (for example, `timeout_ms`); empty without a limit. |

`unverified` is a first-class value and the default for an unknown harness id:
a harness nobody has probed says so rather than inheriting a neighbour's
answer. Adding a harness adapter means adding its measured entry to the
contract before any surface states what it can do.

## Turn record

The object is rendered from
`yoke_contracts.harness_turn_record_capability.HARNESS_TURN_RECORD_CAPABILITIES`.
A **turn record** is the native's own durable account of how its last turn
ended, written by the harness rather than by Yoke. It answers one question: a
turn that ends without firing its turn-end hook stamps no posture, so every
wake for that session resolves an operation its surface does not support, and
the record is the only remaining evidence that the turn is over.

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the facts. |
| `turn_record` | string | `readable` \| `none` \| `unverified`. |
| `turn_record_mechanism` | string | Where the record lives and what its terminal entry looks like. Empty when the class is not `readable`. |
| `verified_on_surface` | string | Session surface the probe ran against, and the only surface a reader is derived for. Empty when unverified. |
| `evidence` | string | How the answer was established — for `none`, why no reader is needed and under what observation that would change. |

`none` is a designed deferral rather than an omission, and its `evidence`
must say so: a harness whose turn end always fires its hook reports itself,
so a transcript read would answer a question the hook already answered.
`unverified` is deliberately not `none` — a harness nobody has looked at is
not a harness known to need no reader, and the probe path derives its surface
set from `readable` entries alone, so an unprobed harness is never read and
never silently assumed healthy.

## Session transcripts

The object is rendered from
`yoke_contracts.harness_session_transcripts.HARNESS_SESSION_TRANSCRIPTS`.
Onboarding an existing project reads earlier sessions for work that never
reached an issue or pull request, on every machine that ran one.

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Canonical Python contract that owns the facts. |
| `store` | string | `local_jsonl` \| `unverified`. |
| `location` | string | Home-relative path pattern of one transcript file. Empty when unverified. |
| `project_match` | string | How one transcript is tied to a checkout path. Empty when unverified. |
| `session_start` | string | `transcript_required` skips a start without a transcript as `skipped:unsaved_transcript`; `transcript_optional` permits registration. A prompt always proves a conversation. |
| `evidence` | string | The reader or inspection that established the layout. |
| `prompt_attestation` | string | `claude_user_rows`: Stop and SessionEnd attest the first operator prompt from this session's transcript rows ([prompt recovery](../../docs/hook-session-registration.md#terminal-hook-prompt-recovery)). `session_end_user_rows`: a top-level `role=user` transcript row attests a prompt at SessionEnd minus `duration_ms`. `deferred`: no reader yet. |
| `prompt_attestation_evidence` | string | The inspection behind the reader, or why it is deferred. |

`unverified` is the answer for a harness nobody has inspected; no surface may
name a transcript location for it.

## Worktree hook enablement

This object is the harness adapter's contribution to linked-lane preparation.
The worktree creator reads the manifest and executes the declared operations;
it does not contain a harness-specific branch for each adapter.

| Key | Type | Description |
|-----|------|-------------|
| `config_path` | string | Repo-relative native hook configuration path, verified when the lane carries one. Machine-wide hooks serve lanes without it. |
| `operations` | list[string] | Ordered enablement operations: `verify_hook_config` and `verify_environment_export`. |
| `lane_local_settings` | object | Optional. `{path, platforms}`: on those `sys.platform` values the harness reads no main-checkout local settings in a lane, so lane preparation copies the checkout's file into a lane that has none (Claude, `win32`). |
| `environment` | object | Workspace export used by hook subprocesses. |
| `command_byte_restrictions` | object | Optional. Byte sequences the harness's own hook-config loader mishandles inside a rendered command. |

The `environment` object has two required string keys:

| Key | Description |
|-----|-------------|
| `root_variable` | Environment variable containing the lane's workspace root (`YOKE_ROOT`). |
| `root_expression` | Shell expression used to resolve that root from the harness payload or current directory. |

Trust and permissions belong to the shared harness setup reconcile, called by
setup, install/refresh, lane preparation, relay harness detection and doctor.
Run `yoke doctor run --only harness-setup --fix` to repair all setup facets;
the reconcile preserves absent homes and refuses modified lane hook content.

`command_byte_restrictions` is present only for a harness whose hook-config
loader corrupts its own file over particular byte sequences, and carries the
canonical `source` constant, the `forbidden_sequences` list, and the `reason`
a renderer or reviewer needs so nobody re-derives it from a silent failure.
Cursor declares it: its JSONC loader strips `/* ... */` comments across JSON
string boundaries.

## Telemetry

| Key | Type | Description |
|-----|------|-------------|
| `canonical_source` | string | Where the canonical telemetry stream comes from (`yoke_core`). |
| `optional_local_sources` | list[string] | Optional supplementary telemetry sources the harness can produce (`hook_logs`, `transcript_logs`). |

## Fallback

| Key | Type | Description |
|-----|------|-------------|
| `when_hooks_missing` | string | Behavior when the runtime floor for hooks is not met (`wrapper_only`). |
| `when_path_unsupported` | string | Behavior when a downstream path is not supported (`return unsupported to core`). |

## Canonical agents

| Key | Type | Description |
|-----|------|-------------|
| `source` | string | Reference into the bootstrap spec naming the canonical-agents tree (e.g., `runtime/harness/bootstrap-spec.json#canonical_agents`). |
| `consumption` | string | Positive descriptor of how the harness consumes canonical agents. Allowed values today: `generated` (Yoke's renderer materializes adapters under `runtime/harness/{harness_id}/agents/` and the harness reads them at runtime); `native` (the harness consumes the canonical bodies directly without an intermediate renderer); `discoverability` (the harness exposes the canonical-agents tree as discoverability metadata only — sessions do not lazy-load these bodies, but the path is surfaced for tooling). |

`consumption` must be a positive descriptor. The legacy `metadata-only` value is obsolete; use `discoverability` when the manifest only surfaces the path without runtime materialization.

## Versioning

The schema in this file is the contract. When new fields are added:

- Update this document first.
- Update the manifest source dicts (or note the new field is optional and document the default), and the doctor checks that read the affected field.

All three manifest files are generated artifacts: the substrate renderer (`yoke_core.domain.agents_render`) materializes them from the Python source dicts in `yoke_core.domain.agents_render_manifests` (`CLAUDE_MANIFEST` / `CODEX_MANIFEST` / `CURSOR_MANIFEST`) and stamps each with the `_generated` marker. The `session_control`, `agent_wake`, `parallel_subagents`, `global_skill`, `personal_agents`, `turn_record`, `session_transcripts`, `machine_hooks`, `session_permission_posture` (Claude) and `shell_tools` objects are composed from `yoke_contracts.session_control`, `yoke_contracts.harness_wake_capability`, `yoke_contracts.harness_subagent_capability`, `yoke_contracts.harness_global_skill`, `yoke_contracts.harness_personal_agents`, `yoke_contracts.harness_turn_record_capability`, `yoke_contracts.harness_session_transcripts`, `yoke_contracts.harness_machine_hooks`, `yoke_contracts.harness_session_permission_posture` and `yoke_contracts.harness_shell_tools` respectively, so those facts are authored in their contracts rather than in the manifest dicts. Author changes in the source dicts or the contract they read, then re-render via the `agents.render.run` function id (operator adapter: `yoke agents render`); `agents.render.check` surfaces drift between the source and the on-disk files. Hand-edits to the JSON files are overwritten on the next render.
