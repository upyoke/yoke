# Harness Adapters

This directory contains harness-specific adapters for integrating agent runtimes with Yoke. Each subdirectory is a complete adapter for one harness.

## What is a harness adapter?

A harness adapter is a thin layer between an agent runtime (Claude Code, Codex, a future runtime) and Yoke's core operator interface. The adapter translates harness-native mechanisms (hooks, config files, CLI wrappers) into Yoke's neutral contract surface. It does not contain business logic.

**Launchers vs shell CLIs:** The adapter entrypoints are Python launchers, not shell-native Yoke CLIs. They bootstrap orientation context and emit the identity contract that the harness should carry into later `/yoke` commands. They do not invoke internal scripts or sub-skills directly, and they do not mutate the parent shell unless you intentionally source/eval their export output.

## Directory convention

Each harness adapter lives in its own subdirectory:

```
runtime/harness/
  bootstrap-spec.json      # Shared startup-read spec (single source of truth)
  bootstrap.py             # Shared startup-read renderer
  project-rules.md         # Shipped doctrine body of every installed project's AGENTS.md managed block
  claude/                 # Claude Code adapter
    manifest.json         # Adapter manifest (identity, affordances, limitations)
    settings.json         # Hook source merged into an installed project's .claude/settings.json
    agents/               # Rendered Claude agent adapters (yoke-*.md)
    # Hook entrypoints live under yoke_core.hooks
  codex/                  # Codex adapter
    manifest.json         # Adapter manifest (identity, affordances, limitations)
    hooks.json            # Hook source merged into an installed project's .codex/hooks.json
    agents/               # Rendered Codex custom-agent adapters (yoke-*.toml)
    # Python entrypoints live under yoke_core.hooks.*
  cursor/                 # Cursor adapter
    manifest.json         # Adapter manifest (identity, affordances, limitations)
    hooks.json            # Hook source merged into an installed project's .cursor/hooks.json
    agents/               # Rendered Cursor custom-agent adapters (yoke-*.md)
    # Python entrypoints live under yoke_core.hooks.*
  {future-harness}/       # Future adapters follow the same pattern
    manifest.json
    agents/
    python entrypoint(s)
```

`project-rules.md` is the one authored source of the Yoke managed block: the yoke-core wheel ships it and the install bundle serves it as `managed_markdown` doctrine. This repository's root `AGENTS.md` has no managed block.

A Yoke source checkout has no project hook, agent, skill or rule views. Hooks, the `yoke` skill and named agents come from the per-machine install ([machine skills and agents](../../docs/public/agents/machine-skills-and-agents.md)).

The agent adapter directories are populated by the substrate renderer (`python3 -m yoke_core.domain.agents_render`) from the canonical bodies at `runtime/agents/{agent}.md`. See [`docs/harness-substrate.md`](../../docs/harness-substrate.md) for the universal-source + per-harness-renderer model.

### Runtime floor classification

The Codex/bootstrap cluster is now Pythonized end-to-end. Entry and hook surfaces route through:

- `yoke_core.hooks.bootstrap`
- `yoke_core.hooks.codex_model`
- `yoke_core.hooks` (shared dispatch entrypoint for both Claude Code and Codex)

## Required adapter parts

Every adapter implements the parts defined in the [Harness Adapter Template](../../docs/harness-adapter-template.md):

1. **Bootstrap Loader** -- loads the [Harness Bootstrap Contract](../../docs/harness-bootstrap.md) startup reads
2. **Capability Manifest** -- `manifest.json` declaring identity, affordances, and substrate limitations
3. **Session Registration** -- records harness identity and binds a launched worker to its exact mandate
4. **Route Wrapper** -- the harness-native skill or prompt surface that hands operator commands to `/yoke` (the repo-local `.agents/skills/yoke` tree both harnesses read)
5. **Smoke-Test Matrix** -- tests for wrapper-only and hook-enhanced modes
6. **Agent Adapter Renderer Pass** -- a renderer pass under `python3 -m yoke_core.domain.agents_render` that fans the canonical bodies at `runtime/agents/{agent}.md` into the harness's native adapter shape (`.md` for Claude, `.toml` for Codex, …). Skill phase files dispatch agents through shared dispatch descriptors that name the agent by descriptor; the harness adapter handles the harness-native call. See [`docs/harness-substrate.md`](../../docs/harness-substrate.md).

## Manifest schema

See [harness-adapter-template.md](../../docs/harness-adapter-template.md) section "Part 2: Capability Manifest" for the full JSON schema and field descriptions.

Key fields:
- `harness_id` -- unique identifier (e.g., `"codex"`)
- `bootstrap.spec_path` -- path to the neutral bootstrap spec JSON
- `supports.command_source` -- normally `"shared_yoke_registry"` for Yoke-owned harnesses
- `supports.disabled_entrypoints` -- shared operator commands blocked by concrete substrate limitations
- `supports.disabled_downstream_paths` -- shared delivery lanes blocked by concrete substrate limitations
- `supports.optional_local_affordances` -- hook events the harness supports (opt-in enhancements)

## Wrapper-only vs hook-enhanced mode

All adapters must work in **wrapper-only mode** -- no hooks, just the entry launcher bootstrapping orientation and emitting the identity contract for later operator commands. This is the safe default.

**Hook-enhanced mode** is optional. When the harness runtime meets the `runtime_minimums.hook_enhanced` floor declared in its `manifest.json` (e.g., `codex/manifest.json` for Codex), a separate hook pack can provide additional guardrails and telemetry. Hooks are never required for correctness.

## Environment variables

The entry launcher sets these variables for Yoke core to consume:

| Variable | Purpose | Example |
|----------|---------|---------|
| `YOKE_EXECUTOR` | Harness identity for session registration | `codex` |
| `YOKE_PROVIDER` | Model-provider identity for session registration | `openai` |
| `YOKE_MODEL` | Runtime-resolved model identifier | `gpt-5.4` |
| `YOKE_SUPPORTED_PATHS` | *(removed)* Capabilities derived server-side | — |
| `YOKE_ROOT` | Repo root (auto-detected from git) | `/path/to/yoke` |

## Session Lifecycle by Harness

Not all harnesses support the same hook events. The table below documents how each harness handles session start, end, and stale-session cleanup.

| Harness | Start Hook | End Hook | Stale Cleanup |
|---------|-----------|----------|---------------|
| Claude Code | `yoke hook evaluate SessionStart` calls `session-begin`; `yoke hook evaluate UserPromptSubmit` re-registers idempotently and renders orientation | `yoke hook evaluate SessionEnd` runs bounded `session-end-if-empty` directly | Yes (fallback) |
| Codex | `.codex/hooks.json` calls `yoke hook evaluate SessionStart` | None: `SessionEnd` is not wired, and `Stop` ends only the turn. A verified process exit ends an empty session | Yes (fallback) |
| Cursor | `.cursor/hooks.json` maps `sessionStart` to `yoke hook evaluate SessionStart`; orientation returns through the reply's `additional_context` | `sessionEnd` maps to `yoke hook evaluate SessionEnd`; `stop` ends only the turn (the IDE surface may never fire `sessionEnd` while a chat stays open) | Yes (fallback) |

Every harness shares the same end behavior. `Stop` ends a turn, so it never ends a session: an idle claimless session stays live while its process runs. `SessionEnd` runs the existing `end_session_if_empty` domain primitive immediately under machine-config `hook_session_end_cleanup_timeout_ms` as the DB busy-wait budget. Claimless sessions end during that hook; sessions with active work claims stay active until release, completion, cancellation, or authorized termination.

Stop runs the promised-work gate. When the session holds a live work claim on a non-terminal, non-wait item and the latest main-agent final text is not an operator question, the gate reads the surface's manifest-owned `stop_denial_continuation` fact. For a session durably correlated with a Yoke relay launch, it also requires `relay_stop_denial_continuation`. Relative hook entrypoints such as Claude's raw `cli` value are resolved within the executor family before those facts are read.

Operator-opened Claude and Codex surfaces can hold the turn with `decision/block` and re-inject a reminder that names its outs (finish the step, release the claim, or stop deliberately); cooldown or ceiling exhaustion allows the turn and records `ChainEndDeferred` at WARN with `reason=reinjection_cap_reached`, the unfinished work, and recovery. An armed Monitor waiter can hold Stop independently of that reminder cooldown. Every hold is bounded by the shared client brake: native stop reentry always allows, and three consecutive identical holds within five minutes exhaust the allowance. Infrastructure failures in Stop, SessionStart and SessionEnd warn and allow; they never request another model turn. See [hook diagnostics](../../docs/public/agents/harness-discovery.md#hook-diagnostics) for the machine-local counter and recovery contract. Headless Claude watcher Bash that omits the documented `timeout: 600000` is denied by `lint-headless-watcher-timeout` (not a blanket Bash rule). Commands that outlive even that ceiling still auto-background; continue the same call until it exits. Stop after that PostToolUse handoff is not held. Parked sessions, the session-end orphan sweep (`outcome=interrupted`), and recorded merge-queue landings remain the documented escapes. A Yoke-launched Claude CLI worker holds the same way: being headless bounds what can reach it *between* turns, not whether a denied Stop resumes the turn it is already in, and the Claude CLI resumes it — the denied Stop returns to the same process, which continues and raises `stop_hook_active` on its next Stop, so its relay-continuation fact is `supported`. Whether the Codex CLI and app-server transports do the same is unproven, so their relay-continuation fact stays `none` until a canary on those surfaces says otherwise. Cursor's Stop renderer cannot block on either surface, so its general continuation fact is also `none`. Those Stops are allowed with `{}`. An operator-opened session records durable deferred-work evidence at WARN with `reason=stop_denial_continuation_unsupported`. A relay-launched worker is instead woken after its turn ends: the gate queues the same explicit stopped-session wake `yoke session-control session wake` sends (`reason=relay_continuation_wake_queued`), counted against the reinjection ceiling and cooldown; at the cap (`reason=reinjection_cap_reached`) or on a named wake refusal (`reason=relay_continuation_wake_refused`) it mails steering the reason and recovery instead. Cursor's print mode — every relay launch and resume — fires no `stop` at all, so cursor-cli declares `turn_end_event=SessionEnd`: the gate also runs first in the SessionEnd chain for that surface and applies the same relay wake or deferral from the turn-ending `sessionEnd`, never holding it. An active claim prevents empty-session cleanup, while the Cursor CLI's liveness-only process anchor lets relay liveness prove a terminated worker dead without treating its multiplexed host as ambient session identity.

### Stale-Session Reclaim

Every harness also shares the same SessionStart stale reap: once the starting session is registered, `yoke_core.hooks.session_start_stale_cleanup` runs `clean_stale_harness_sessions` on the same busy-wait budget, so abandoned actives are swept whenever any session starts. Registration comes first because a resumed session arrives with an old heartbeat and would otherwise be the sweep's own candidate. Both control-plane transports reap: the client-side dispatch runs it for a control plane this machine can open, and `yoke_core.hooks.remote_lifecycle` runs it server-side for relayed SessionStart events, where the client has no local database to open and skips. The reap is idempotent, so a checkout machine running both halves is harmless.

`clean_stale_harness_sessions` is the shared janitor for both harnesses.  It:

- Derives activity from first-class session heartbeat, active-claim timestamps, and `harness_sessions.last_tool_call_at`; the events ledger remains telemetry rather than liveness state.
- Uses `session_stale_ttl_minutes` (default 20) for sessions with no active holdings and `session_stale_ttl_with_holdings_minutes` for session-owned strategy-document locks. A persisted active work claim protects its session with no inactivity bound, including after relay restart and process exit.
- Emits one `HarnessSessionStaleReclaimed` event per reclaimed session with `stale_minutes`, `last_event_at`, `released_claim_count`, `executor`, and `reason`.  Per-claim `WorkReclaimed` events still fire from `reclaim_stale_session` for audit continuity.
- Grounds "in flight" in evidence that is still current. An unfinished `session_tool_calls` row only counts while it is the session's newest recorded activity; once the session records activity after the call opened, the row is residue from a harness that never wrote its completion and no longer shields the session. Without that grounding a harness that never closes its rows makes every one of its sessions permanently unreclaimable, whatever its executor.
- Reports `skipped_between_turns` with `reason=active_work_claim` for work claim holders and `reason=between_turns` for other sessions inside their retention bound. The persisted claim is read before startup and periodic cleanup and checked again at the reclaim boundary.
- Clears the session's chain checkpoint as part of the reclaim: chain budget is a live session's to spend, so a collected session's leftover checkpoint can no longer refuse later end attempts with `chain_pending`. The `HarnessSessionStaleReclaimed` event reports `chain_checkpoint_cleared` and `chain_checkpoint_step`.

### Hook Failure Telemetry

When a `SessionEnd` cleanup fails to complete cleanly — DB contention, cleanup exception, OS error, or missing session identity — the Python owner emits a `HarnessSessionHookFailed` event with `hook_event`, `executor`, `reason`, `latency_ms`, `stdin_state`, and `session_id_source`.  The old `>/dev/null 2>&1 || true` pattern used to swallow these failures; now the ledger carries a registered, queryable failure signal so operators can distinguish "hook never fired" from "hook blocked on stdin" from "cleanup failed".

Codex Stop stdout remains exactly `{}`.

### SessionEnd Cleanup

`yoke_core.hooks.session_end_cleanup` is a thin bounded wrapper around the existing `end_session_if_empty` domain primitive. It emits `HarnessSessionHookFailed` only when the in-process cleanup cannot complete cleanly.

Codex Stop fires at the end of every assistant turn and ends no session. Codex wires no `SessionEnd`, so an empty session ends when the relay proves its process is gone (at once for a Yoke launch, after the stale TTL for a hook-written process anchor) or when the stale sweep reaches it.

## Related docs

- [Harness Bootstrap Contract](../../docs/harness-bootstrap.md) -- neutral startup expectations for all harnesses
- [Harness Adapter Template](../../docs/harness-adapter-template.md) -- five-part template with manifest schema
- [Harness Substrate](../../docs/harness-substrate.md) -- universal-source + per-harness-renderer model, session cwd binding, path-claim enforcement boundary
- [Hook Parity Map](../../docs/hook-parity-map.md) -- three-tier hook classification across harnesses
