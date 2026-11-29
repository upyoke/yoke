# Steering report delivery

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Sessions](index.md) > Steering report delivery
<!-- /yoke:breadcrumbs -->

Inspect delivery waits, deployment runs, shared capacity and report deltas.

## Landed work, dead waits and dependencies

Landed-without-close-out uses item merged_at or merge_queue_landed_at plus
nonterminal state; control-plane observer records landing even if waiter died.
Each row is classified from the item's own done-gate facts (`load_item_facts`),
never from holder posture. A release-status item whose active flow targets a
tier and has no succeeded or independent delivery reports one compact line.
It names the run holding the landing, or says `awaiting next FLOW release`
with remerged or unreadable custody when applicable. Without a run holding
the landing, a frozen item instead reads
`Frozen · releases don't deliver it · code merged; item QA paused`.
The line adds holder context in parentheses and offers no wake or close-out
command. No deployment target reads
`close-out ready`; a recorded delivery, unreadable gate fact, unavailable flow,
non-release status or actionable run keeps full detail and recovery. Section
owns these rows; never duplicates idle/live holders or members already shown
in deployment runs.

Custody batches landing receipt reads and reuses one comparison source per
project and release commit. Definite containment answers for full commit hashes
are cached across requests in bounded process storage, keyed by repository and
commit pair; unknown answers retry. Membership, holder and flow state stay live.

Close-out requires holder claim: never propose seat recovery against a live
holder. Orphan rows alone name pinned workflow recovery including --result/
--verification when close_out_evidence_gate requires them. Custody agrees with
enrollment: delivering-in-run, `delivered to ENV; owes #N on ENV` once it
succeeded, no-release-holds-it or merged-again-since-run. A non-release status entered after landing reads
`re-landing owed` (no delivery wait): wake holder to review and merge, else
re-enter bound skill. Losing custody changes identity/wakes; moving releases
does not. Landing age starts at merge; queue waiters go quiet after its idle limit.

Dead waits scan recent outbound conversation for real interrogative/explicit
reply requests, not confirmations or latest message alone. Reply already received
wins; ended answerer or terminal answerer's item proves no reply possible.
Live answerer is unresolved; no question means no row. Steering-role question
survives seat succession and belongs to awaiting-seat count, not dead waits. Dependency deadlocks, waiting chains and waiting to land — loops, the blockers holding the most work, unstarted blockers stalling work in progress, and committed work held until its blockers land — are described in [steering-report-dependencies.md](../functions/steering-report-dependencies.md), with the rule that steering keeps dependencies minimal.

## Deployment runs

All nonterminal project runs show run/status/flow/current stage/age, outstanding
blocking obligations/total and determinate reds. Tables and bounded QA/current
receipts/latest reds/resolved decisions load once per request, not per-run
query cascades. Healthy running rows have no actionable mark/recovery.

Red rows name requirement/member and containment against that member's own
project pin: release_lineage for run project, bound start commit for others.
Never compare across projects. Definite remediation outside frozen lineage
cannot pass here: at independent item QA the red member stays, its rework
merges, and the next release from a containing commit takes the run over and
carries the member and its QA; remove-item is only for a member leaving scope.
A shared gate needs a superseding run above remediation. Unknown containment
holds. Unreadable
provider/source evidence is unproven with reason/recovery, not a report failure
or invented impossibility. No recorded merge makes no containment claim.
Report never terminalizes, waives or supersedes.

At scoped QA stage, outstanding is native qa_stage_outstanding. Each waiting
member reports blocker count and newest owner notice: wake-pending, woken-time
(failure-handoff labelled) with furthest receipt acknowledgement/delivery, or
not-woken reason (expired/failed/cancelled, no holder/seat, gone/stale driver).
One notice + at most two addressability reads per run; detailed requirement
reasons stay on `yoke deployment-runs stages RUN`. Wakes precede empty-member
close-out; missing wake is a defect, not instruction to message owners manually.
A member holding an open `wake_path: manual` requirement (no run recorded, not waived/superseded/retracted) gets one wake per requirement, recipient session and evidence digest asking its owner to check `wake_evidence`, run the case if it exists, else stay parked; schedule a timed recheck for the earliest evidence can exist; its line shows that wake's state. Section "waiting on manual wake" lists run, item, requirement, case, `wake_evidence`, claim-holder session, and the member's `yoke qa plan run`. An owner holding a pending scheduled recheck reads `session S (mode M, next recheck HH:MMZ)` (`MM-DD` prefixed when not today, UTC) with no liveness; one without reads `session S (liveness, mode M) — no recheck scheduled`; `--json` carries `next_recheck_at` (instant or null). Rows enter the fingerprint (requirement, owner) but never `actionable`: evidence can take days.

Waiting-only-to-be-driven means created with no live driver. created + live
driver may be silent phase; executing does not call for duplicate drive even
with no obligations. Other stages use native unresolved_blocking_qa and
blocking_obligation_total. Only red or created/no-outstanding/no-driver shapes
require decision; re-drive recovers a proven dead driver. No timeout/auto-cancel.
Current-stage resolved approval/rejection shows request/time while run remains
there; decision_requests.consumed_at is item-lifecycle consumption and cannot
prove deployment-stage action.
Member closure is a separate population from run-bound QA. Once settlement
begins, current canonical membership, target deferral, delivery/QA prerequisites,
landing evidence and closure dependencies explain each independently blocked
member. Ready siblings are labelled held atomically; they need no separate
repair. Deferred other-target acceptance stays owed without becoming a run
blocker. Resolved requirements disappear on the next read and change the report
fingerprint. A settling run never infers all-clear from zero run-bound QA;
closed members can still have finalization effects pending. Read
`yoke deployment-runs get RUN` for the same member diagnostics and recovery.
Reads never prepare close-out, materialize plans, accept QA or dispatch a driver.


Stage age is deployment_runs.current_stage_entered_at, atomic on stage change
including complete; same-stage re-drive preserves age. NULL/no source clock is
unknown, never run-start or source-QA age. Boot adds column without backfill.

## Inbox, shared placement and capacity

Awaiting-seat counts unacknowledged parked/ended-seat reports. Acquire gives
each a seat session receipt (hook-injected), prints each `yoke messages
acknowledge MESSAGE-ID` (first 20; unresolved seat = not injectable); the JSON
digest repeats them. No unacked inbox: the delivery hook re-presents those.
Every holder appears once in its most specific alarm/landed/live section;
ordinary live-claim inventory is not an idle alarm. Empty sections print nothing.

Single scope adds launchable machine/surface pairs from preview's actual
eligibility, per-surface requested/served model/effort/context counts, origins,
capacity and plan meters. Differing requested versus served remains labelled.
Cursor Models includes grok-*, cursor-grok-* and composer-*; other selections
use Other Models. One CURSOR_MODELS_FAMILIES owner supplies report/preview/
Machines/model-reference split; Claude/Codex name actual vendor counter.
Unreadable meters show reason/recovery from shared guidance: stale_credential
and cursor_secret_store_missing (Windows Cursor's default DPAPI `auth.dpapi`
sign-in is absent or unusable) reauthenticate that machine; credential_expired
renews on next Claude CLI use; http_429 means throttled, not signed out;
cursor_secret_store_unsupported (Credential Locker or another Windows store) and
others retry next refresh. Except after those two sign-in reasons, the relay
keeps the last read windows until each resets.
Plan-limit reads never gate launches.

HTTP failed-probe evidence includes status, UTC response time, Retry-After and
safe rate-limit headers in relay log/cached window reason/Fleet row; excludes
credentials/cookies/body. Retry-After is evidence, not changed four-minute cadence.

Levels dry-run actual launch-create --level under seat actor authority, lowest
first with glyph/source project/universe/default. Each option/machine weighed
shows → chosen, ✓ launchable, ✗ blocker/reset/eligibility reason. Pools show
share/headroom/per-worker split/reset, unreadable or no-published-meter.
Summary says next placement/rule/why or no-capacity refusal. Live worker count
includes assigned launches; placement splits each pool among the workers on
that machine whose model it covers. Missing actor shows unavailable/preview
command. JSON levels retains
source/live_workers/glyph/chosen/rule/reason/candidates. Item posture level
shift/min/max/reason overrides show once per item; JSON level_overrides retains.

Capacity reads connected relay rows, including capped/unlaunchable machines:
lanes/free GB/load/cores/cap source, AT CAP refusal or unreported/update recovery.
Lane count includes live sessions + assigned not-yet-registered launches; burst
cannot borrow the same slot repeatedly. Eligibility omission never means roomy.

Combined pull prints machine/model/headroom/Test Machine/levels blocks once,
each distinct placement retained; project counts once regardless of seat count.
Scope sections keep work/alarms/claims/model-aware launch balances/origins.
Deployment/landed/mail/unregistered/abandoned project-wide facts merge once
under first project heading; empty document seats collapse to one line and
empty digest headings vanish. JSON retains complete per-scope facts.

## Delivery, fingerprints and pull deltas

Held live seat + interval suffices for empty-inbox model-visible hook delivery,
marked control-plane facts. Message leases do not wait for report composition:
one structured event reply carries envelope; report follows empty hook rather
than holding 30-second lease/ranking or appending unparsable second bytes.
Hook and watcher use same compact digest/closing marker/actionable sections,
and full-read/help pointer (unacknowledged messages are re-presented by
message delivery, not the report); deliver=true/shared delivered
record prevents reprinting other's report. Worker mail wakes normally; no mail
is still followed by next due hook report.

Hook and watcher reserve last_steering_report_at before composition, so only one
build runs per window, including denied, cut-off or failed replies. A watcher
question-status change requests an early window only when the saved question
fingerprint differs; a lightweight question-only read detects that change
without composing the schedule. Settlement
records last_steering_report_fingerprint only when the report survived the byte
ceiling. Failed delivery leaves the old fingerprint; the next interval retries.
Watcher replies carry the digest and compact disappearance identities, without
the full body or full scope facts. A skipped window preserves watcher row memory.

Project-policy defaults: staffing 5 minutes, idle 20, interval 2. Staffing age
starts when pickable: later item change/claim release. Idle is last tool silence,
independent of staffing. One combined composition per interval, except for a
changed question; changed digest,
including decisions, causes attachment, actionable scopes first.

Fingerprint is age-blind and covers rendered digest: run stage/count/reds/
containment, stranded session/kind/model, project-wide rows once. Full-only live
inventory/balance/placement/capacity/meters/models/relay changes do not wake.
Ordinary delivery-progress states are excluded; native-held is included.
Timed detectors avoid normal claim boundary gaps; positive native death/dead
wait/launch-correlation failure is immediate. Alarms due without delta still
remain alarms. Quiet holder custody never expires from report age.

Human pull defaults to changed held scopes/inbox/unattended/shared-machine
sections + unchanged count. Nullable session-owned age-blind checkpoint survives
calls without telemetry/new table. --full returns all/advances checkpoint; --json
keeps complete facts without consuming it; project filter retains other scope
checkpoints. Hook/watcher intervals use separate existing record. Invalid
checkpoint refuses steering_report_read_state_invalid; get --full replaces it.

`yoke session-control surface-policy disable --project P --machine M --surface S --reason TEXT`
marks one pair; read its --help before mutation. Preview/
create/native wakes skip it with reason/enable recovery, existing sessions stay
up; yoke status lists marks. No auto-trip/probing/counters.

Watcher SIGHUP/SIGINT/SIGTERM reaps child groups and writes interruption/sentinel.
Missing dead-writer sentinel is interrupted; watch tail diagnoses, raw capture
precedes retry. Evidence get FETCH JOB STATE succeeded means file fetched,
not native alive. A report's wake carries only rows new or changed apart from
ages/instants, under their parent lines; raw keeps every report and stall line
whole. Drain ready lines before waiting; forward the report in one write.
Parked release holder awaiting newer candidate stays expected after removal.

Watcher remembers printed holder/landing/run rows, project facts under stable
lexically-first held descriptor despite actionable reorder. Removed row emits
one in-block no-longer-listed cause (active/parked/released/merged/closed/finished)
from already-read current facts, then forgets it; no sticky rows. Hook-delivered
current report yields only those removal lines. Unknown cause names full report
read; retained PR detail is last observed, never fresh evidence.

Fleet activity, launch, message, landing, decision, and report-delivery clocks remain aware instants internally. Report JSON and full clock labels emit fixed-six UTC or null; brief calendar reset labels remain human display. Delivery interval compare-and-set includes the exact native cutoff, preserving microseconds and offset equivalence. A missing clock is unknown; a malformed supplied clock refuses. Earliest landings and latest decision answers compare instants, preserving identity ties and explicit null order.

## Test Machines

### Reset debt

A host with an owed reset and a live QA execution lease reads
`reset owed after <execution id>`, with no recovery command. This includes
companion hosts held by a walk. Let that execution finish its cleanup.
When no live execution holds the host, the report reads
`reset owed (automatic reset pending)` until a reset is attempted. A failed
reset receipt changes the line to `machine_needs_repair: automatic reset failed`
with the failure code and the reset command for the owed baseline.
JSON `reset_debts` rows name the `test_machine`. Held rows carry `execution_id`
and a null `recovery`. Other rows carry the recovery command and a null
`execution_id`. A failed attempt also supplies `error_code`.

### The one Test Machine queue

The report lists the one Test Machine queue, oldest waiter first:
`Test Machine queue #<position>: session <id> (execution <id>) waits for <need>
since <instant>`. The need is one machine (a run's `--test-machine`, resuming
on the machine holding its state, or a manual claim), `any of` the machines whose OS and
capability tags match, or `all of` a simultaneous host set. JSON `reset_debts`
carries each waiter as a row with `position`, `session_id`, `execution_id`,
`queued_at`, `test_machine` (the need) and a null `recovery`; queue rows are not
actionable.

## Related

- [Steering report](steering-report.md)

For evidence that depends on time or traffic, the holder schedules its own recheck:
`yoke sessions wake schedule --at 2026-12-01T12:00:00Z --reason "check the required traffic evidence"`.
Choose whenever the evidence could plausibly exist (a date for time-based evidence,
a sensible interval for event-based evidence), and schedule the next one after every
recheck that still finds none; the holder cannot park without one. The durable wake
uses the same manifest-qualified relay as other messages. A release takeover moves
the requirement and its QA without sending this notice again, and sends no
takeover notice to a manual-only holder that holds a scheduled recheck; changed
evidence or a new holder gets a fresh notice.
