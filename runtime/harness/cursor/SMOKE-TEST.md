# Cursor Harness Smoke Test

Validation runbook for the Cursor adapter, mirroring
`runtime/harness/codex/SMOKE-TEST.md`. Run wrapper-only steps first; the
hook-enhanced steps assume Yoke's hooks are installed: the machine hooks in
`~/.cursor/hooks.json`, or an installed project's `.cursor/hooks.json` merged
from `runtime/harness/cursor/hooks.json`. Expected values below were measured on
Cursor IDE 3.14.7 / cursor-agent 2026.07.23-e383d2b; newer builds may move.

## Wrapper-only

1. `cursor-agent status` — confirm authenticated identity.
2. From the repo root, `cursor-agent -p "run: yoke status" --trust --force`
   — confirm the CLI executes `yoke` from the login-shell PATH.
3. `yoke sessions begin` shape: confirm a session registers with
   `executor=cursor`, display name `cursor-cli`, and appears on the board
   with the Cursor glyph.
4. Read `yoke sessions identity` and confirm capability support matches
   the shared registry and Cursor manifest.

## Hook-enhanced — CLI surface

5. Run a probe prompt via `cursor-agent -p … --force` and confirm, in order:
   - `sessionStart` fires and its `additional_context` orientation reaches
     the model (have the model echo a token from the orientation block).
   - `beforeShellExecution` deny: a command matching a deny lint is blocked
     **despite `--force`**, the model reports the `agent_message`, and
     `postToolUseFailure` records `failure_type=permission_denied`.
   - `preToolUse` fires for `Read`/`Write`/`Task` with canonicalized
     `tool_name` (`Shell` payloads arrive as `Bash` after the parser).
   - `sessionEnd` fires at process exit with `reason`/`final_status`, and
     no `stop`, `afterAgentResponse`, or `beforeSubmitPrompt` fires: print
     mode's turn end is that `sessionEnd` (the manifest's
     `turn_end_event=SessionEnd`). With a live mid-lifecycle claim and no
     operator question, confirm a relay-launched worker records
     `ChainEndDeferred` with `reason=relay_continuation_wake_queued` and the
     relay resumes it through the stopped-session route; an operator-opened
     print-mode session records `reason=stop_denial_continuation_unsupported`
     at WARN.
   - The session row's `model` is the variant Cursor's own conversation
     `store.db` records for the run — including the effort tier, and never
     the launch's `requested_model`. A run whose store names no model yet
     records `unknown` and heals on a later hook event.
   - A launch naming a model puts `--model` on its native new-chat print run
     and does not pass `--resume`; confirm with `ps` on the live native and
     against the store's `modelName`. An actual wake must pass `--resume`.
   - The registered row's `native_thread_id` equals the hook payload's
     top-level `conversation_id`, and its machine anchor records the
     `cursor-agent` pid plus start time for relay liveness.
   - **The run itself must exit 0**, and `.cursor/hooks.json` must carry no
     `afterAgentThought` entry at all. That event fires inside the token
     stream, and a hook there breaks the stream whatever it replies:
     `cursor-agent` reports `RetriableError: WritableIterable is closed`
     after burning its reconnects. Check the exit code, not just the
     session row — an earlier revision recorded the model correctly on runs
     that were all failing. Any entry for that one event is the regression.
   - Repeat step 5 against a **stopped** session with a pending message
     (`cursor-agent --resume <id> --print …`): the run must exit 0, the
     envelope must arrive in the `sessionStart` reply's
     `additional_context`, and the turn must run the acknowledgement
     command before it ends.
6. Confirm a print-mode prompt sets `first_user_prompt_at` and `probe: false`
   in `yoke sessions get SESSION` even though Cursor fires no
   `beforeSubmitPrompt` or `stop`. SessionEnd recovers the stamp from its
   observation time minus `duration_ms` if the transcript has a user row.
   Also check that an executed tool appears in `tool_call_count`. Cursor
   still fires no `subagentStart`/`subagentStop` for a print-mode `Task`.
6b. Confirm which config a tool call actually fires. In a workspace that
   carries BOTH `.cursor/hooks.json` and `.claude/settings.json`, Cursor
   routes every tool call through the imported Claude `PreToolUse` /
   `PostToolUse` hooks and does **not** fire its own
   `beforeShellExecution` / `preToolUse` /
   `postToolUse`; only `sessionStart`, `sessionEnd`, and `stop` fire on
   both configs. Verify by running one shell command and one file read and
   watching which hook commands execute. That asymmetry is why the
   imported-Claude deduplication covers lifecycle events only
   (`CURSOR_DUAL_CONFIG_RUNNER_EVENTS`): treating an imported tool hook as
   a duplicate discards the tool call's only hook invocation, which
   silently costs the session every guard, telemetry write, heartbeat, and
   inbound message injection. If a newer build starts firing both for tool
   events, widen that set rather than reintroducing a blanket skip.
6c. PreToolUse coverage. Claude `settings.json` PreToolUse is matcherless so
    every tool that can fire a hook reaches the runner (chain selection stays
    in `HOOK_ORDERING` by `tool_name`). Cursor-native `preToolUse` matches
    every tool except `Shell` (`^(?!Shell$).+$`), which gates on
    `beforeShellExecution`; `postToolUse` is matcherless, so Shell completes
    there and `afterShellExecution` stays unwired. Tools Cursor
    never hooks — observed: `Glob`, `GetDynamicTools` / MCP-style calls —
    emit neither Pre nor Post; that is a declared harness gap, not a matcher
    miss. `HC-pretool-posttool-coverage` fails when a surface's PreToolUse
    count falls materially below its PostToolUse count.
6d. Mid-turn delivery. While a relay-launched worker's turn runs shell
    commands, send it a message (`yoke say --stdin --session <session>`).
    The envelope must arrive in the next `postToolUse` reply's
    `additional_context` — a Shell call included — and the recipient's
    `injection_count` must move within one tool call. A `PreToolUse` round trip never counts as a
    message probe on Cursor, because nothing injects there.
    Repeat in a folder with no project hooks (no `.cursor/hooks.json` or
    `.claude/settings.json`): the machine-wide `postToolUse` in
    `~/.cursor/hooks.json` carries the envelope, and the message reaches
    `injection_count` 1 and is acknowledged before the turn ends. Inside a
    project the machine-wide entry steps aside, so each tool call runs one
    PostToolUse evaluation and the message is injected once.

## Hook-enhanced — IDE surface

7. Open the repo in Cursor IDE, send one agent prompt, and confirm
   `beforeSubmitPrompt` (with `attachments` naming `AGENTS.md`), `stop`,
   and `afterFileEdit` (via a Write-tool edit) all fire. The session
   registers with display name `cursor-desktop`.
   Every Stop reply is `{}` because the manifest declares
   `stop_denial_continuation=none`. With a live mid-lifecycle claim and no
   operator question, confirm the Stop allows and records `ChainEndDeferred`
   at WARN with `reason=stop_denial_continuation_unsupported`, the unfinished
   work, and recovery. Confirm the registered row's `native_thread_id` equals
   the hook payload's top-level `conversation_id`.
8. Dispatch a project subagent and confirm `subagentStart`/`subagentStop`
   carry `parent_conversation_id` equal to the top-level session id, and
   that the subagent's own tool calls arrive under the subagent session id
   with `container_session_id` resolving to the top-level session.
9. Confirm exactly ONE `harness_sessions` row exists for the whole run —
   sub-session ids must not register.

## Approvals and network sandbox

13. In an installed project, confirm `.cursor/cli.json` and
    `.cursor/sandbox.json` are regular files (not symlinks) and that
    `yoke doctor` reports `HC-cursor-permission-config: PASS`.
14. With the taught zero-prompt posture set in Cursor's settings, run a
    network-touching `yoke` read in a fresh session and confirm it completes
    with **no** permission or network prompt and **no** `full_network`
    request. Confirm in the same session that hook telemetry recorded the
    call — the posture must not cost hook delivery.
15. Run an entire dash end to end (network `yoke` commands, git, merge) and
    confirm zero prompts throughout while `HookDispatchTelemetry` events keep
    arriving for the session.

## Registration proofs

10. `yoke sessions list` shows the session
    with `executor=cursor`; `HC-executor-canonicalization` passes.
11. `yoke agents render --check` (drift gate) passes with the Cursor
    outputs enumerated.
12. Session-end defense: close the IDE window mid-session and confirm the
    session row survives when claims are held (`end_session_if_empty`
    skip path), then reactivates on the next hook event.
