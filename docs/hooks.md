# Hooks Reference

Harness-native startup, guardrails, telemetry and session end run through Python
owners. See [registration outcomes](hook-session-registration.md) when diagnosing hooks.

Print-only shell calls (`-h`, `--help`, `--version` as the only arguments) skip guards before dispatch; Yoke command words resolve through the CLI tree. Both relay halves use `chain_registry.help_only_chain`; guards that must inspect help opt out in `HELP_EXEMPTION_OPTOUTS`. Delivery and observation remain active. Pipelines such as `yoke items --help | head`, operands, forwarding separators and compound bodies retain guards; guard authors add no local help check.

## Canonical owners

| Surface | Owner |
|---|---|
| SessionStart hook (session registration, emits `HarnessSessionStarted`) | `yoke hook evaluate SessionStart` |
| UserPromptSubmit hook (startup orientation and its re-delivery, emits `HarnessSessionSentFirstUserPromptSubmit`; idempotent re-registration safety net) | `yoke hook evaluate UserPromptSubmit` |
| Session end (guarded end-if-empty; live claims keep the session active) | `yoke hook evaluate SessionEnd` |
| Pre-tool guardrail deniers (Bash / DB-command lint, policy deny). Guards return a plain deny reason in `HookDecision.message` and check identity in `audit_fields["check_id"]`; `guard_denial_identity` binds the footer and registered id, and `decision_render` alone builds each harness envelope; guards never read their warn/deny mode: `yoke_core.hooks.mode_gate` alone applies `.yoke/lint-config`, stamping `policy_mode` and turning a warn-configured deny into a non-blocking warn. The runner records each denial, warn or declared `suppression_attempted` outcome as one `HarnessToolCallDenied` row (`yoke_core.hooks.guard_denial_record`). The row names the same registered check id the rendered denial shows. | `yoke_core.domain.lint_db_cmd` (DB-command branches retain `lint-sqlite-cmd`; nested-Claude branches use `lint-nested-claude-cli` — classified on the caller's harness family by `yoke_core.domain.lint_nested_claude_cli` and keyed to its own `lint_db_cmd_nested_claude_cli` setting — or `lint-remote-claude-cli`), `yoke_core.domain.lint_main_commit`, `yoke_core.domain.lint_tc_label`, `yoke_core.domain.lint_write_path` |
| Pre-tool observer (emits `HarnessToolCallStarted`, whose captured instant is the start endpoint PostToolUse measures `duration_ms` from) | `yoke_core.domain.observe_pre` |
| Post-tool telemetry (emits `HarnessToolCallCompleted` / `HarnessToolCallFailed` / `HarnessToolCallStructuredExit` / `HarnessLifecycleMutationDetected`, runs anomaly detection, measures `duration_ms` between the two captured endpoints) | `yoke_core.domain.observe` for `PostToolUse` |
| DB error annotation | `yoke_core.domain.db_error_hook` |
| Emergency status repair | `yoke_core.engines.repair_status` |

The `yoke hook evaluate` CLI is the stable boundary project hook configs call; the spelling is identical on every transport. Other Python modules above are internal policy/telemetry owners executed behind the runner, not copy-paste hook config commands.

`Stop` ends a turn, never a session. `SessionEnd` calls `end_session_if_empty`,
which preserves a session that still owns unreleased work claims, a
session-owned strategy document lock, a keep-alive hold, or a pending delivery.
It does not drain claims. Where `SessionEnd` does not fire, a verified process
exit or the stale sweep ends the session. The keep-alive hold is how a
session that legitimately holds nothing — one whose whole job is to be a live
wake target — survives idle reaping: `yoke sessions keepalive hold <session-id>
--reason ...` leases it, and the lease expires on its own.

## Transport and resident

Project hook configs call `yoke hook evaluate <event>`. Each non-dry invocation
sends event/payload, pid/ppid, cwd, environment and installed revision over a Unix
socket to one evaluator per machine user. The resident imports the engine once, reuses an HTTPS pool and isolates callers. Dry runs stay local; the active connection selects in-process or HTTPS evaluation.
A new resident listens first, then imports the SessionStart and UserPromptSubmit chains and the orientation composer before it answers; hooks that connect meanwhile queue for that load (`yoke_harness.hook_resident_warmup`). On native Windows only, with a registered project and a relay whose build is the `yoke` hooks run, the standing relay keeps it warm: once per quarter idle window its maintenance probes a resident of that build (which resets the idle clock) or starts one through the same start lock and pipe, and it never pings another build's resident, which retires at idle (`yoke_cli.hook_resident_keepwarm`). The trade-off is about 80 MB of private memory held for the login, accepted where Cursor's first turn missed its budget on a cold resident; macOS, Linux and WSL keep idle retirement. Without a relay the first hook starts it, as before. A caller that left before sending its request is dropped quietly. On a local universe the two session-hook dispatches, the anchor liveness probe (`sessions.list`) and the orientation's setup-facts read (`onboard.checklist.get`), register only their own handler domain (`ensure_handlers_loaded(domain=...)`), never the whole catalog; any other function registers every remaining domain once (`yoke_function_registry.register_domain`).

On HTTPS, the client reads the payload and detects executor/agent identity once.
It evaluates the chain's client-home policies through
`yoke_harness.hooks.local_subset.evaluate_local_subset`, collects the client
facts the rest of the chain reads, then sends the remaining chain to
`POST /v1/hooks/evaluate` with machine credentials, hook schema, event, stdin,
executor, agent type, entrypoint, model, execution level, those facts and the
remaining deadline. Identity fields are client-owned: the server cannot inspect
local transcripts, caches or launch inputs.

Any deny wins. A client deny returns immediately without posting; a server deny
relays verbatim and discards client advisories. Two allows join sibling advisory
envelopes through `decision_render.merge_allow_stdout`. Local-state delegation
is recorded in the server's `degraded` list; it means delegated, not disabled.
The same chain machinery preserves each policy's fail-open/fail-closed behavior.

### Policy homes and client facts

Every chain policy has exactly one home, declared once in
`yoke_contracts.hook_runner.policy_home` and read by both relay halves:

- `CLIENT` — the verdict needs the client machine and no control-plane state
  (destructive-git, tmp runtime import, file-line hint, DB-error advisory,
  unmatched glob, backtick search, local privacy, and `session_dispatch`).
  The client runs it; the server skips it.
- `SERVER` — the verdict needs only the payload and control-plane state.
- `SERVER_WITH_CLIENT_FACTS` — the verdict needs control-plane state plus named
  client observations, and reads only those facts, never its own machine.

`yoke_harness.hooks.client_facts.collect_client_facts` observes exactly the facts
a chain names, on every path: the relay ships them in `payload_extra`;
`yoke_core.hooks.local_entry` and `python3 -m yoke_core.hooks` merge them in.
Each rides under its own key (`yoke_contracts.hook_runner.client_facts`):
headless launch, capture-file state and scratch roots, write-target resolution
with ignore status and live lanes, machine settings, the Yoke source root,
recent `main` commits, Git commit facts, client home, scratch and Claude job
roots, the fleet-watcher observation and turn-end evidence; the lint-config
snapshot rides with every chain. A missing fact reads as absent and the policy
applies its documented no-fact behaviour; a failing collector writes
`YOKE_CLIENT_FACT_FAILED: <fact>` to stderr. Watcher captures must nest under
the calling session. The server binds verified bearer actors to registered
session rows (`actor_id` matches local machine-actor resolution).

`tests/hook_policy_homes/` checks the table against the chains and scans every
function a server-run policy reaches for local reads (subprocess, environment,
filesystem, cwd, home, `__file__`); each needs a new home, a named fact, or a
written reason in `local_read_reasons.py`.

Setup and `yoke hook resident restart` start the resident and prove it with a dry
evaluation, so a first session meets a warm evaluator; otherwise the client starts
it on demand. It binds its socket before importing
the evaluator, so callers during a cold start queue and are answered once it
loads. It retires after ten idle minutes; a request for a different installed
revision closes acceptance and re-execs into the current immutable CLI release,
retaining the start lock; it holds its release's lease, so updates never delete it. Source development
keeps its interpreter. Shutdown drains evaluations for five seconds and observations
for two seconds, warns on timeout, and continues. Pre-fix residents need one
`yoke hook resident restart` from the operator after installing the corrected CLI.

Socket/protocol/startup/crash failures use the canonical in-process evaluator, limited to
the budget left. An over-long socket path moves under the shorter of `TMPDIR` and `/tmp`,
else refuses `YOKE_HOOK_RESIDENT_SOCKET_PATH_TOO_LONG`. A named stderr warning is
rate-limited across processes to once per five minutes (an unwritable marker stays quiet
and still evaluates); `HookDispatchTelemetry` names `evaluator=inprocess` and the reason.
`yoke watch doctor -- --only hook-resident` (client machines only) reports a down or stale
resident as FAIL with `yoke hook resident restart` and the log; an idle retirement is
normal, and the next hook restarts it.

### Deadlines and degradation

One hook process has one budget: `YOKE_HOOK_TOTAL_TIMEOUT_MS` (default 20000ms) from
its start, capped 5 s below the shortest manifest `machine_hooks.hook_timeout_seconds`
and Claude's SessionEnd `timeout` (25 s; without it Claude cancels SessionEnd after
1.5 s), so the ceiling is 20 s (`yoke_contracts.hook_budget`). Connecting, starting, restart handshakes and
the answer all spend it; the resident evaluates inside what is left. A launched resident that exits before listening ends the
wait (`YOKE_HOOK_RESIDENT_START_FAILED`). Under two seconds left skips the fallback.
A hook never locks a harness: budget (`hook_budget_exhausted`), resident, relay,
transport, scope or config failures and crashed guards allow every event; only a
guard that ran and denied blocks (`yoke_contracts.hook_runner.degraded`). Each such
call repeats one warning: guard rules are NOT enforced, the cause, the operator
(never agents) runs `yoke hook resident restart` from their own terminal, and
`YOKE_HOOKS_OFF`. Claude Code and Codex show it as `systemMessage`, Cursor in
`user_message`/`agent_message` or `additional_context`. For a folder and its
subfolders use `yoke folder disable PATH`; `yoke folder enable PATH` restores.
[What Yoke sends](public/agents/harness-discovery.md#what-yoke-sends) owns scope and privacy.

`yoke hook resident stop`/`restart`/`verify` SIGTERM, then after ten seconds SIGKILL, residents proven by
start time; a loading one exits at once. Failures name a running pid or held start lock with recovery;
a restart accepts a resident a live hook launched meanwhile. A failed Windows pipe accept is logged and retried after 100ms; five in a row end the resident, and the next hook cold-starts one.

The engine's `hook_runner_total_timeout_ms` ceiling (default 10000ms;
`yoke_core.domain.hook_runner_deadline`) bounds the policy chain the engine runs.
Client policies consume the hook process's own budget (default 20000ms, above) in
order; POST uses the remainder and passes `deadline_ms`; the server clamps that
remainder to its 10000ms ceiling and stops launching policies at exhaustion.
A computed deny survives expiry. Otherwise `degraded` includes
`deadline_exhausted` and `deadline_skipped:N:a,b,c`. Server metrics are
`yoke.hook.wait_ms` and `yoke.hook.requests`, with
`outcome=completed|timeout|denied` also in the response.

Timeout (reported as “timed out”), unreachable host, non-200 or invalid response degrades only the server
half to that warned allow. Already-computed client allow context survives; a client deny never enters that path. Claude's output
writer sends plain exit-2 denial reasons and guard/environment notices to stderr.
Codex/Cursor retain stdout verdict envelopes; allow context uses stdout.

### Lifecycle deduplication and orientation

`yoke_core.hooks.dispatch_dedup` collapses lifecycle repeats with the same
session/event and byte-identical payload inside `DISPATCH_DEDUP_WINDOW_SECONDS`,
recording `HookDispatchDeduplicated`. Machine-local markers are scoped by run
half so client/server cannot consume each other's markers. `PreToolUse`,
`PostToolUse`, `PostToolUseFailure` and `PermissionRequest` always evaluate
individually with their tool-use identities.

`session_orientation_delivery` claims each attempt under a per-session lock, so parallel hooks (Cursor's postToolUse) deliver once.
A deny or crash settles the claim lost. Any claim ends at its hook client's deadline (`deadline_monotonic`, sent to the resident and passed to the fallback); a later finish neither confirms nor settles.
The next context event retries: Claude/Codex per prompt, Cursor on `session_orientation_redelivery_events`. A retry labels context and emits `YOKE_ORIENTATION_REDELIVERED` on stderr.
The delivered marker proves Yoke produced the block before that deadline (allow stdout kept during server degradation counts), not that the harness or agent received it.
A reply lost just before the deadline, or after the client read it, is not retried. `resets_orientation`
clears the markers on `SessionStart` `source` `clear`/`compact` (Claude, Codex) and Cursor
`preCompact`, so the block returns after a context restart. See [native discovery](public/agents/harness-discovery.md).

### Read-only observation batches

An HTTPS server advertising `read_only_observation_batch_v1` permits resident
local evaluation of tool events whose complete canonical chain contains no
decision-making guard. Classification follows chain ordering, not an allowlist;
Bash/Write/Edit guards remain synchronous. The session's first read-only event
and another at least every two seconds still relay for message injection. Other
events return locally and queue unchanged started/completed/dispatch telemetry.
The queue flushes in order every two seconds or 32 observations; heartbeat and
tool-activity state advance on commit with that bounded lag. Older servers keep
the synchronous path until they advertise support.

A 4xx other than 408/429 drops the rejected batch and emits
`YOKE_HOOK_TELEMETRY_BATCH_REJECTED` with HTTP status, rejection code and recovery.
Transient failures retry with geometric backoff to a 30-second ceiling for a
bounded attempt count, then drop. Queue length is capped. While retained,
`YOKE_HOOK_TELEMETRY_FLUSH_FAILED` reports depth and oldest age; discarded work
emits `YOKE_HOOK_TELEMETRY_DROPPED`. Disposable observations never block sessions
or pin residents/revisions; operational state has durable owners.

Evaluate and batch share `yoke_contracts.relayed_session_identity`. Unstamped
payloads receive conversation-alias shape checks. The client folds unmapped raw
conversation identities to empty and sets no stamp; a valid machine-local Cursor
mapping can legitimately use the conversation id as canonical session id.
Batch authorization additionally refuses a stamped session row belonging to
another actor with `HOOK_OBSERVATION_SESSION_DENIED`. A stamped id with no row
yet is accepted so its observation can register it. This actor check is
batch-only; do not add it to evaluate and block live tools during registration.

## Timing and diagnostics

The client captures interpreter process start and final stdout time. It sends
completion over the existing resident socket, adding `client_wall_ms` to matching
`HookDispatchTelemetry` without another network request on the decision path.
The configured in-process path records or relays the same field. An unconfigured
thin client leaves disposable telemetry unrecorded and never imports the engine
solely to report it.

`yoke hook evaluate` is answered before the `yoke` command registry loads, so
the short-lived process imports only the socket client. The resident resolves a
request's project membership once and keeps each directory's Git main checkout
for its lifetime. Over https the server opens one database connection before
the chain (project authorization and scope), registers sessions before responding,
and defers observations, turn posture, lifecycle and telemetry. Background writes use a two-second lock wait; skipped writes never change guards.
Telemetry adds `server_wall_ms`.

Fallback appends `YOKE_HOOK_PHASE_TIMING` to the machine cache's
`hook-evaluator/evaluator.log` with `resident_wait_ms`,
`fallback_ms`, `client_wall_ms` and `fallback_reason`; unmeasured phases say
`not-measured`, never zero. Set `YOKE_HOOK_PHASE_TIMING=1` for healthy calls too.
Timing details never appear in harness chat. The log line contains durations
and a refusal code, never payload/environment/secret;
rendering cannot delay or fail the tool. Resident wait includes connect/restart/
response; fallback includes its synchronous completion telemetry.

Every public install, reinstall and upgrade runs `yoke hook resident verify`: stop
the old evaluator, dry-evaluate the installed one, then stop it, so no resident
outlives the installer. Uninstall stops it before removing the machine home and CLI.

```text
yoke hook resident restart
```

Use this machine-local command to repair an unavailable evaluator; its named
failure points to the resident log. It works without a configured connection
and shares one implementation across Claude Code, Codex and Cursor.

```text
yoke sessions hook-overhead [--hours N] [--json]
yoke hook benchmark --samples 5 [--json]
yoke hook benchmark --samples 5 --compare REPORT.json
```

Hook overhead reports Pre/Post client p50/p90/mean, evaluator p50, remainder and
timed/total coverage. Evaluator includes hosted server or local/admin in-process
work. Tool mean/p95 and coverage use repaired owner timestamps, globally and per
harness. `ACTIVE*` counts distinct telemetry-emitting sessions in a fixed hour;
it is neither a live roster nor simultaneous execution. `--hours` sets the
observation cutoff.

The benchmark runs harmless `true` between normal guarded Pre/Post evaluations.
It records harness/surface, available revisions, exact window/count/coverage,
durable phase context, command and envelope times. Save JSON for comparison.
Different harnesses/surfaces/revisions/commands/counts, pending delivery or missing
coverage are incomparable. A phase missing after a limit-filled query is
incomplete; client-wall completion still in flight is pending, not inferred
from stderr. Live roster and running-session bucket proxy are separate evidence.
See [performance diagnostics](public/operations/performance-diagnostics.md).

### Captured endpoints and unknowns

Tool `duration_ms` is captured end minus captured start, scoped by
`(session_id, tool_use_id)`, never ingest time. Batch delivery records its separate
`ingest_lag_ms` and `ingest_lag_status` in `context.detail`; replay retains the
same duration.

A completion arriving first inserts one closed call with its end in both
endpoints. `session_tool_call_start_reconcile` later updates only `started_at`,
keeping the earlier valid start; outcome, completion/activity count remain and
finished work never reopens. Duplicate/replayed starts change nothing.
`observe_timing` owns vocabulary/classification; `observe_db_reads` resolves start.

Every completion carries `timing_status`; only `measured` has a real duration,
including measured zero. Other statuses have null duration:

| Status | Meaning |
|---|---|
| `unknown_no_call_identity` | Missing session/tool-use id; native Cursor shell hooks omit correlation/duration (`yoke_contracts.cursor_shell_timing`). Count as unsupported coverage, omit latency statistics. |
| `unknown_no_recorded_start` | Missing start or completion placeholder after the 15-minute delivery window. |
| `pending_start_delivery` | Missing opening observation while completion is inside that window; pending, not incomplete. |
| `unknown_no_captured_end` | No captured completion instant. |
| `unknown_lookup_failed` | Lookup failed; telemetry never blocks the tool. |
| `invalid_endpoint_format` | Timestamp unreadable. |
| `invalid_negative_elapsed` | End before start: writer clock skew. |
| `invalid_implausible_elapsed` | More than a day indicates unrelated endpoints; genuinely long calls are measured, not capped. |

Reports exclude unknown durations from statistics while retaining coverage
counts. Starts or client wall inside the delivery window remain pending.

## Configuration and trust

- A Yoke source checkout has no project hook files; machine hooks run every event ([guard scope](public/agents/harness-discovery.md#guard-scope)).
- Claude: `runtime/harness/claude/settings.json` is the rendered hook pack;
  project install writes no `.claude/settings.json` hooks. Claude owner markers
  make those entries no-op when Cursor scans them; `.cursor/hooks.json` is
  Cursor's sole Yoke hook owner.
- Codex: `runtime/harness/codex/hooks.json` is the rendered hook pack; no project copy.
  Setup trusts only Yoke's handlers in `$CODEX_HOME/hooks.json` (normalized
  `trusted_hash` in `$CODEX_HOME/config.toml`) and keeps a person's handlers'
  trust as it was. Yoke trusts no project or lane `.codex/hooks.json`; see
  [Codex](public/agents/codex.md).

Per-agent lifecycle hooks belong to adapter frontmatter: canonical bodies in
`runtime/agents/`, generated Claude adapters in `runtime/harness/claude/agents/`,
installed per machine in `~/.claude/agents`. Use `yoke agents render`; never hand-edit adapters.

Claude hook schema is all-or-nothing: malformed entries disable the entire
settings file. Use nested `{hooks: [{type, command}]}`, not flat `{type, command}`.
If hooks appear dead, inspect CLI startup for `Settings Error`.

Subagent frontmatter carries no `SubagentStop` hook, and no harness config wires
one: a worker commits every completed change before it returns. A delivered
`SubagentStop` still routes through the shared runner to `session_dispatch`.

`session_dispatch` is a client-home policy. On HTTPS the client runs its
machine-local SessionStart duty through `yoke_harness.hooks.session_lifecycle`:
it never fetches or moves the default branch, and only persists
`YOKE_SESSION_ID` into Claude's `CLAUDE_ENV_FILE`. The relay records the Codex
runtime cache. The control-plane duties run on the server: registration through
relay ensure-register, end-of-session cleanup and the stale-session reap through
`yoke_core.hooks.remote_lifecycle`, and the slim resume block through the
`yoke_core.hooks.session_resume_block` chain policy. The Codex start marker guards only in-process registration.
## Fleet delivery

On a model-visible event, the hook leases pending messages for its session.
Opening and woken sessions use the same path. Settlement marks `injected` only
when aggregated output actually contains the authenticated lease token.

Whole bodies that fit are injected; oversized bodies use a stub with sender,
bounded first-line preview and `yoke messages get MESSAGE-ID`. Stored full body
is unchanged. A stub settles its envelope and wake like a full body. Sibling
budget deferral stays pending as `deferred_for_budget` for later hooks, has no
overflow-drop retry limit and raises no desktop absent-operator wake notice.
Envelope fitting belongs to decision render; raw stdout fitting to delivery.

Composition orders messages, hints, then fleet report, capped by
`yoke_contracts.hook_inline_context` and each manifest's
`session_control.inline_context_bytes`. Successive hooks drain backlog, and
file-overflow top previews cannot hide messages behind Monitor reminders.

Automatic deployment close-out failure notices name unsatisfied ids and
`yoke qa gate-summary --item PREFIX-N --target implemented`. Missing landing
notices name fields, `yoke merge item` recovery with `--result`/`--verification`,
and `yoke items get PREFIX-N body`; they avoid embedding the full refusal.

An empty inbox writes nothing. If an exact-session receipt remains pending but
nothing attaches, `session_message_delivery_probe` records the refusal phase:
`probe_session_not_deliverable`, `probe_no_leasable_receipt`, `probe_lease_failed`
(exception class only), or `probe_subagent_exit` (left for the parent: a deferral).
Receipt/session/event/reason identity folds repeated declines into one attempt row
in `yoke messages get <id>`; a failed probe write logs its exception class.
Unresolved hook session and non-injectable harness event remain silent. Rationale: [undelivered envelope records its reason](archive/decisions/undelivered-envelope-records-its-reason.md).
## Parity and events

Consult [hook parity](hook-parity-map.md) before assuming equivalent surfaces.
Codex has no distinct `PostToolUseFailure`; its PostToolUse payload supplies Bash
failure telemetry. Events use `yoke_core.domain.events`; guardrails refuse
unregistered names with registry-add recovery. See [event contract](event-contract.md)
and [generated event catalog](event-catalog.md).
