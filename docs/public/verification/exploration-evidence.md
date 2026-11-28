# Exploratory access and evidence

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Verification](index.md) > Exploratory evidence
<!-- /yoke:breadcrumbs -->

Use the declared substrates, retain evidence and submit a verdict or decision disposition for an exploratory mission.

A mission with no declared host explores on the controller: no Test Machine
lease, walk-start, walk-end, host command, restore receipt or reset debt.
The host procedures below apply only when the case names a Test Machine,
an OS, a specific host capability or a host baseline. Test Machines are clean
by design: each baseline walk starts from its golden copy. A missing tool
means the baseline is broken; run `yoke test-machine reset NAME` then
`yoke test-machine verify NAME`. If required evidence lives off that host,
change the case to declare its actual evidence location before rerunning.

## Substrate Access

The review dispatch supplies an exact host command template:

```text
yoke --env <connection> qa mission host-command --item PREFIX-N \
  --execution-id <execution-id> --requirement-id <requirement-id> -- ARGV...
```

This command revalidates subject ownership, the parked execution, immutable
case snapshot, and retained lease before resolving client-local Test Machine
credentials. It accepts bounded argv rather than shell text and returns
redacted output. Argv paths name the **Test Machine's** filesystem, so the
session-cwd write-authority guard exempts them; a shell redirect after the
argv still runs locally and stays enforced. Guards see that argv only on a
direct call, so never wrap host-command in your own script. To copy a file
from the Test Machine, use `host-copy` with the same mission flags:

```text
yoke --env <connection> qa mission host-copy ... --from REMOTE_PATH --to LOCAL_FILE
```

It writes the file's exact bytes to `LOCAL_FILE` and prints its byte count and
`sha256`. It refuses a file over the QA artifact limit (20 MB), a missing
path, a directory, an unreadable file, and any path inside the mission scratch
directory, which holds staged secrets; each refusal names its recovery. On
native Windows it also refuses a path through a link or junction
(`host_copy_path_has_link`) and a file another program holds open against
readers (`host_copy_file_locked`). A log a program is still writing copies.

On native Windows, host-command argv starts the named executable directly
without a shell, so a bare `yoke` does not find the installed `yoke.cmd`
shim. Pass the shim by its full path, such as
`-- C:\Users\USER\.local\bin\yoke.cmd --version`.

For session-start receiving proof, read the delivered marker on the receiving
host through the same `host-command` template with `-- cat MARKER_PATH`.
Resolve `MARKER_PATH` in that hook's scratch namespace: configured
`YOKE_SCRATCH_ROOT`, machine `temp_root`, or OS temp, followed by the project
(or projectless authority) namespace and
`hook-markers/session-orientation-delivered-SESSION_ID`. Record its path,
`byte_count` and `sha256` with the harness, session and released CLI identity.
These values describe the final context body's UTF-8 bytes, after merging and
budgeting, without the JSON envelope. Compare them with the actual emitted
body where available. Cursor transcripts do not retain hook bodies: collect
its marker values explicitly. A missing, empty or invalid marker is incomplete
emission evidence; inspect hook stderr and repair its named failure before a
fresh receiving run. The marker proves hook emission; native receipt and
readable teaching still need the receiving session's evidence.

At `--timeout-seconds` (default 60, at most 900) a `--gui-session` command's
whole process tree is stopped; a Yoke `setup`, `connect` or `onboard` that may
wait on approval needs 600+.

Use `--test-machine NAME` before `--` to command a companion declared in the
case's `method_config.test_machines`; omitting it targets the retained driver.
Every declared host must still have its execution-owned lease. An outside
host is refused with `mission_machine_not_declared`, naming the allowed set.
Companion commands use that host's lease without resetting it or staging
mission secrets. Self-host setup creates its first-boot token on that host;
keep it in the bundle's owner-only secrets directory and remove the bundle
when the walk finishes. Mission scratch and `walk-start`/`walk-end` stay on
the driver. Companion command access records durable reset debt before
returning command authority, even if the command later fails. Before another
case uses that companion, a verified `yoke test-machine reset` clears the
owed baseline; driver teardown leaves the companion's debt in place. Any
chain that does not end on a proven baseline restore, including an as-is or
inherit chain, owes a reset to the host's last verified baseline, and the
next case on that host resets first.

Missions are walked one at a time, in bundle order, because they share the
plan's retained hosts. The walker dispatch carries two commands.
`walk-start` runs before any other host command: it re-reaches the baseline
the docket proved, since later cases ran (never in a continuation), checks
disk space, restores declared OS packages and creates the owner-only scratch,
printing its `scratch_path`. The Test Machine's OS owns that location and its
commands: `/tmp/yoke-qa-mission/<execution-id>` (mode `0700`) on macOS, Linux
and WSL; `%USERPROFILE%\AppData\Local\YokeQaMission\<execution-id>`, with an
ACL that names only the test user, on native Windows, where the profile reset
preserves it. `walk-end`:

```text
yoke --env <connection> qa mission walk-end --item PREFIX-N \
  --execution-id <execution-id> --requirement-id <requirement-id> --run-id <run>
```

Where the product reads a secret on stdin, pipe it and touch no disk at all.
Otherwise every file carrying a token or password is staged inside that
directory and nowhere else, never a loose temp-directory path. `walk-end`
removes the directory with plain OS commands (no Yoke install on the host).
On Windows it uses the same native directory removal as the stale scratch
sweep. This supports long descendant paths and removes junctions without
following them. Walk-end restores the declared starting state, and records that restore as a
`starting_state_restore` artifact on the mission's run. A failed restore records
reset debt. If a retry verifies the owed baseline for that walk under its
live lease, the restore itself pays that debt before review releases the
host. The command exits non-zero
naming `mission_scratch_not_removed` (removal counts only when the removal
command exits 0 and the probe finds no directory), `mission_scratch_state_unknown`
(the probe itself never ran: SSH lost, timed out or the command was missing;
restore SSH access and re-run), `starting_state_restore_failed` (with the
`yoke test-machine reset` recovery) or `starting_state_restore_unrecorded`.
`yoke qa plan review-submit` refuses with `mission_walk_unfinished` while any
mission's scratch is still on the host. Both delete a stale owner marker.
If walk-end reports `mission_scratch_not_removed`, it keeps the lease and
prints the restore result. Rerun walk-end to verify cleanup and record the
restore receipt.
Genuine member removal keeps a walk's Test Machine: the
execution stays under a recorded abort and holds its lease, so no other QA gets
that host before teardown. Its original session runs `walk-end` on the held
lease; finishing it releases the host and settles the execution aborted with
`deployment-member-removed`, even after local failure on the host. `walk-start` and
`host-command` are refused with `mission_member_removed`, and no other abort
releases that lease (`qa_abort_walk_end_required`). When that session has
ended, the refusal names
[`yoke qa plan reconcile`](../functions/qa.md#reconcile-a-stranded-execution)
for a steering seat instead.

An abort of a walking mission keeps its Test Machine the same way, whether its
owner or a steering seat (including a takeover's) runs `yoke qa plan abort`.
The abort records cancellation and keeps the lease and mission access; a
steering abort returns `stop_request`, and the owner's own abort refuses with
`qa_abort_walk_end_required` once cancellation is recorded. Each mission access
reply then carries a `mission_walk_stopped` notice naming the cleanup still
owed. The walker finishes cleanup and runs `walk-end`, which releases the host
and settles the execution aborted with the abort's reason.

Before any walk, an abort of checked-in docket preparation refuses with
`qa_abort_restore_pending` and keeps the lease, not a hold-over. The runner
finishes its blocking call, restores the baseline unless just proven, and its
`mission.ready` receipt settles the abort with no walk. The runner checks in
before it powers on a cloud host, so the lease and every companion lease stay
in that custody through power-on; a cancelled or ended execution stops first.

`walk-end` stores the restore receipt, releases the lease and settles the
execution in one transaction. It owes a reset only when the receipt does not
prove the baseline. If the receipt cannot be stored (a storage failure or a
secret in the receipt), it refuses with `mission_restore_evidence_failed`,
names the cause, commits nothing and keeps the lease; fix the cause and rerun
the same `walk-end`. A `qa_plan_busy` refusal is a lock wait, not a restore
failure: rerun the same `walk-end`. Every refusal states the lease and
execution state it left in place.

A release takeover preserves the execution, evidence and custody under its new
owner; it does not request removal cleanup. Inherited QA also survives successor
deployment failure and remains available for continuation and review. The same
execution-ID commands resolve current authority without rewriting saved evidence.

When a non-inherited deployment run fails or an explicit cancellation ends it, the original session can still
run the dispatched `walk-end` command on its recorded host. Teardown removes
scratch, records starting-state restore, releases its cleanup lease and settles
a pending abort with the run status in the release reason. Other sessions
cannot take over this cleanup path.

Walk-end never removes what the walk created outside its staging, such as
repositories, accounts or records the product registered: the walker removes
them with the product's own commands before walk-end and reports anything it
could not remove ([Cleanup](exploration.md#cleanup)).

On macOS, append `--gui-session` when a command needs the login keychain or
window server. Three apparently different failures share one diagnosis:

- screenshot capture cannot create an image from the display;
- switching to the audit session is not permitted;
- a keychain-backed CLI reports OAuth expired and unrefreshable while its
  credential file is unchanged and the console session works.

They mean the command ran in the wrong session. Retry through the Terminal
GUI-session bridge before diagnosing broken credentials or privacy settings.

Use the declared browser-control substrate for web interaction. Test Machines
start without Yoke. A mission naming browser identities uses the managed browser
even when it installs nothing. When no identities are named, use it only if the
walk installed Yoke. The dispatch's
lease-routed `yoke qa browser setup` materializes the packaged runtime and
`yoke qa browser step --base-url URL --step-json JSON` drives it one chosen
step at a time. Start with `--keep-open`, keep the returned `check_id`, and
pass `--check-id ID --keep-open` on intermediate steps. Omit `--keep-open` on
the final step, or run `yoke qa browser stop --check-id ID` to close early.
Each sequence has a private browser copied from the identity's sign-in state.
Use `--page NAME` for several pages within that check; the default is
`exploratory`. An idle browser exits after ten minutes.
Without identities, open pages with `yoke browser open --project P --identity
NAME URL` through the lease, naming the project's `default_identity`: a
visible window of the machine's operator identity, already signed in. Drive it
through screenshots and keystrokes; the stock desktop browser is never used.
On native Windows the lease starts `yoke browser open` and the managed
`yoke qa browser` commands in the test user's desktop.
Never install Yoke on a Test Machine to get a browser.
Agents do every step an agent physically can, including permission prompts and
code approvals in the signed-in browser. Only the user's own password, MFA code
or passkey returns a human gate naming that entry, host, substrate and resume state.
Case `method_config.browser_identities` wins; otherwise dispatch supplies project
identities covering the target origin. The walker picks the needed account,
verifies identities and uses `--identity NAME` for its steps. See
[browser sign-in identities](browser-identities.md).
The mission execution contract above governs every host command.

## Evidence Discipline

Perception is disposable. A walker may inspect hundreds of screens, DOM states,
or command outputs while deciding what to do; those observations are not
automatically evidence.

Attach deliberate proof that makes a finding or human gate independently
understandable. The dispatch carries the single runtime-owned artifact limit,
and the shared artifact-add surface rejects attachments beyond it. Never make a
parallel run to evade the cap, and never attach credentials or secret-bearing
content.

On a clean walk, attach one deliberate proof of the good outcome as `evidence`
before submitting the review, within the same runtime artifact limit.

A mission attaches evidence as bytes, never as a path on the test host. That
host's starting state is restored when the walk ends, so an artifact row
naming one of its paths outlives its own file: the row survives and the
evidence does not. The artifact-add surface refuses a mission handle this
control plane cannot read and names the byte-carrying recipe instead — the
walker's own `--content-file` when it walks on the target, or the bytes read
back through the remote command when it drives the target from elsewhere.

The ranked written report is the primary deliverable. Each finding should name
observed and expected behavior, impact, minimal reproduction, confidence, and
supporting artifact ids when present. The report must state every important
area that could not be verified and why.

## Verdict Submission

After all walker returns are incorporated, the main agent sends one complete
stdin batch through the exact `submit_command` in the dispatch:

```json
{"verdicts":[{"requirement_id":123,"verdict":"pass|fail|undetermined","rationale":"non-empty written report"}]}
```

Include exactly one row for every bundle case. `undetermined` is earned by the
artifacts already attached to that capture and requires a rationale naming what
remains undecidable. It halts the item until a project owner or operator records
the canonical evidence decision, so choosing it deliberately spends a human
interaction. If the case never ran or produced no artifact, record the failed
or `blocked_on_precondition` execution outcome instead; that asks no person and
returns failure to the scheduler. Do not map either condition to pass.

When setup stops a mission before product proof, finish `walk-end`, then use
`yoke qa plan abort --item PREFIX-N --execution-id <execution-id> --reason
"blocked_on_precondition: <named prerequisite and recovery>"`. The docket
settles as `capture_failed`, `blocked_on_precondition`, verdict `error`, with
`mission_setup_blocked` and the stop reason. Diagnostics and starting-state
restore receipts remain attached; neither counts as product proof or asks a
human for approval. If no reviewable cases remain, abort closes the review
bundle without a reviewer or review wake, allowing a fresh execution after
you resolve the prerequisite.
Completed product captures in a partial walk retain their review authority.

## Decision Disposition

An `undetermined` verdict raises a `qa_needs_review` decision request against
its requirement. That request exists because the walk could not determine a
verdict, so it belongs to the walk: when the plan execution reaches any
terminal state — completed, aborted, or error — every review it raised is
withdrawn in the same transaction, carrying the execution's state and its
`release_reason` onto the decision as the recorded reason. A requirement that
another live execution is still walking is retained; the subject-state
contract refuses to withdraw a decision whose subject has not ended.

Termination preserves [review authority for completed captures](requirement-state.md),
missions included. A stopped execution has no host lease, so its review bundle
dispatches no walker and `walk-start` refuses with `agent_mission_access_failed`
naming `review-begin`. The owner judges each mission recorded before the stop
from its recorded evidence and submits through the same `review-submit`; a
docket holding only setup and restore receipts is not product proof.

An `active` or `walking` execution whose owner has
stopped reporting progress is reaped into `aborted` with `release_reason`
`stale-heartbeat` after 30 minutes without a walk heartbeat or tool call by
the owner or its subagents. A live, parked owner keeps its walk on hold
(see *Holding a Walk, and Continuing a Settled One*, which also covers
`waiting` and `awaiting_walk_review` walks, freed only by their owner's end). Reaping is
deliberately blind to row vintage: a stranded execution written before
executions carried an execution target still settles, because resolving that
target is a precondition for *running* an execution, not for abandoning one.
For the same reason abandoning a non-progressing execution is open to any
session on its subject — the session that owned a stranded execution is by
definition the one that is no longer there. A live execution, or one whose
owner is parked and still holding it, stops from another session only through
a live steering seat. That abort settles nothing itself: it records a stop
request, the receipt's `stop_request` names the owner session, and the owner's
runner stops at its next case check-in or host heartbeat, cleans up its host
and settles the execution under the steering reason. A waiting or
awaiting-review execution has no runner driving it, so the steering abort
settles it directly. Any other caller is refused with
`qa_execution_stop_requires_steering`.

That parked-owner exemption leaves one execution that no session ends on its
own. A member
parked on a release wait holds an item-level execution its own walk opened,
and when the run delivering that member scopes it a run-bound execution
instead, the run-bound one produces the evidence while the item-level row
stays live forever: the done gate reads any live item-level execution as
unsettled, so the member can never close. Release settlement resolves it
without any session's abort, because the only rows it takes are
ones that recorded nothing at all — cursor still at zero and no
`qa_plan_execution_results` row. Such a row carries no evidence, so aborting
it discards none; it ends with `release_reason`
`superseded-by-run-scoped-item-qa`. An execution that recorded any result
keeps blocking and keeps its owner. Terminalizing one of these blockers by
any route replays the settling run's settlement on that same event, so a
shared gate that already passed never waits on a hand re-drive.

Reaping and withdrawal run together whenever the Inbox is read, so a reader
never sees a blocking row that blocks nothing. Run the same convergence
deliberately, with a receipt naming what was reaped, withdrawn, and retained:

```text
yoke decision-requests dispose-ended [--project-id N ...] --json
```

The pass is kind-blind: it applies each kind's own subject-state contract, so
it also releases, for example, a strategy-revision review that a later
revision has superseded.

## Related

- [Exploratory missions](exploration.md)
- [Browser identities](browser-identities.md)
