# Recover failed item delivery QA

<!-- yoke:breadcrumbs -->
[Getting started](../index.md) > [Command and technical reference](../guide/reference/index.md) > [Verification](index.md) > Failed item QA
<!-- /yoke:breadcrumbs -->

The item owner keeps responsibility for failed item-scoped delivery QA.
The release driver arranges delivery; steering ensures the correction has an
owner and that the original owner resumes. A new item never waives failed QA.

## Inspect and classify

Start with the failed result, or the member failure notice's run, stage, item
and requirement ids:

```text
yoke deployment-runs get RUN
yoke qa requirement get --requirement-id <requirement-id>
yoke qa run list --requirement-id <requirement-id>
yoke items dependency list ITEM --json
yoke workflows item get ITEM
```

Record the failed requirement and verdict, run, stage, member, deployed target
and candidate, and diagnosis. The execution's owner already receives its own
result; the failure handoff suppresses a duplicate notice to that session.
A failure discovered by the driver routes to the member's holder, or its
project's steering seat when no holder exists. A failed
[shared plan group](deployment-plan-execution.md#plan-groups) notifies only the
driver, falling back to its starting session, then steering. This includes an
aborted attempt that saved no result and has no live retry. The driver owns triage:
choose which attaching items owe fixes and send only those back for implementation,
or retry, record an authorized waiver, or remove an item. The notice names the
existing commands; [plan groups](deployment-plan-execution.md#plan-groups) also lists them.
Pending, failed and passed shared plans send no holder notice. A single-member
plan stays with its member holder, with ownership fixed at item QA entry.
Closing the group withdraws its pending driver notice. Read named delivery failures; absence of a notice does not clear the
failed requirement.

- **Product defect:** fix current-item failures in that item by default under
  [failure ownership](../agents/rules.md#failures).
  Refresh its required survey, take its pinned workflow's ordinary rework
  transition, retain its claim and lane, correct, verify and merge. The driver
  settles the old run without changing its frozen pin; arrange a later run
  containing the correction before retrying delivery QA.
- **Setup failure:** diagnose and repair the environment or runner through its
  existing procedure. Record an explicit blocker while repair is outstanding.
  If the code under test is unchanged, rerun scoped QA on that same deployed
  candidate after setup is restored; retain required cleanup and custody proof.
  A settled roster reprints its verdicts: use the help's `--replaces` recipe
  for a fresh capture of the failed requirement on that same target.
- **Case defect:** repair the case when the product meets the intended outcome
  but the probe does not. Use the [correction-only replacement recipe](deployment-plan-execution.md#plan-groups)
  or [the walker recipe](walking.md#launch-a-walker); retain the failed attempt and require a passing
  independent verdict on the replacement. Other failed or owed cases stay owed.
- **Pass proven outside the run:** when another session's read proves the
  outcome, record the pass, then attach that read's output to the same run:
  `yoke qa artifact add --requirement-id N --run-id RUN --artifact-type command_output --content-file PATH`.
  A stage credits only a pass with attached evidence; a bare pass refuses
  `passed_without_evidence` and names the run. Then make the case
  [self-contained](case-attachment.md#self-contained-cases).
- **Unclear cause:** investigate now and retain the failure evidence. Do not
  park on an unnamed future fix or report success from an unproven diagnosis.

For a pinned workflow whose rework stage is `implementing`:

```text
yoke lifecycle transition ITEM --from release --to implementing \
  --reason "Post-deploy QA found a member code defect"
```

## Record a separately owned correction

Use a separate correction only when existing ownership/conflict rules or an
explicit operator decision justify it. Record a closure dependency only when the
finding is in ITEM itself and another item must land first; a report that
names other items is not a reason to depend on them. Name the fix's owner and
item, tell steering what must be staffed, and write the dependency before
waiting:

```text
yoke items dependency add ITEM FIX operator --gate-point closure \
  --satisfaction fact:merged --rationale "Delivery QA retests this correction in the same release"
```

Read `yoke items dependency add --help` first. ITEM is the failed dependent;
FIX is the blocking correction. Only ITEM waits. Choose the milestone from
what the retest actually requires:

- `closure` says when the dependent must stop: it may work but cannot complete
  before the condition holds. It does not deploy the fix or select a QA target.
- `fact:merged` requires the fix on trunk. Use it when the fix ships in the
  same release as ITEM: the retest
  then sees the fix without waiting for its delivery.
- `status:done` requires the fix item's completion under its pinned workflow.
  Use it when completion is sufficient; it does not require a named environment.
- `fact:deployed:ENV` additionally requires durable completion delivery
  attribution to that registered environment, including its run and candidate.
  Use it only when ITEM truly needs the fix live before its own release. A
  fix that ships in ITEM's release cannot be delivered first,
  so release composition skips ITEM. Reaching `release`, merging, or merely
  having a successful run is insufficient.

Do not make the fix wait for the failed item's completion in return.
A `dependency_cycle` refusal names the cycle and recovery; ask steering to
resolve the ordering rather than weakening a real wait. The
[dependency model](../items/model/dependencies.md) owns milestone semantics.

Release composition normally skips dependents of unshipped blockers. Its
existing same-run exception admits both when the blocker is enrolled in that
run or is an eligible candidate shipping with it; a held blocker holds its
own dependents back. This is release admission, not persisted satisfaction or
proof that QA can already see the fix. Confirm the deployed candidate contains
it and the named environment qualifies before retesting. A completed blocker
with the required attribution remains satisfied while siblings wait or fail.

## Checkpoint, retain ownership and resume

Before parking, append the item's Progress Log with the failed requirement,
run/stage/member/target, diagnosis, correction item and owner, exact gate and
satisfaction milestone, retained claim and lane, next command and resume
condition. Keep full evidence in the item's artifacts when needed.

```text
yoke items progress-log append ITEM --headline "delivery QA blocker" --stdin
yoke sessions touch --mode parked --reason "waiting for FIX to meet its milestone for item QA"
```

Park only on an explicit blocker. Keep the work claim and lane; do not end the
session or release ownership to wait. The item's own release wait needs no
self-dependency. When a dependency becomes satisfied, the control plane sends
one notice for that edge to the dependent's holder, otherwise to steering,
naming what cleared and other unmet gates. Coordination-only edges send none.
A notice is evidence to reread, not proof that all current blockers cleared.

On any notice or manual resume, reread the dependency list, current run and
requirement evidence. Check every remaining blocker, including QA outside the
cleared dependency. Then identify the qualifying deployed run, stage, member
and target. Item QA resolves to the live run (created, queued or executing)
whose open requirement rows name the item at that stage, wherever those rows
point now, a takeover successor included. Rows count while they are not
waived, superseded, retracted or passed; a shared plan's memberless rows never
select a run for the item form. The run must be executing the stage:

```text
yoke qa plan partitions --item ITEM --stage STAGE --deployment-run-id RUN --project P
```

With no open rows yet, a run executing the stage qualifies when one of the
item's cases targets that run's environment, read from each case's own
`target_envs` rather than its plan's header. When more than one run
qualifies, `qa_item_stage_ambiguous` lists each run's id, environment and
open requirement ids; name one with `--deployment-run-id RUN` beside
`--item ITEM --stage STAGE`. The same flag works on `qa plan materialize` and
`qa plan rematerialize`; the server refuses a run the item is not a member
of, or one holding none of its stage QA. Stage wakes and refresh recipes
already name their run.

When a live run holds the item's requirements but has not reached the stage,
`qa_item_stage_unavailable` names that run, its status and its current
stage. Wait for its stage wake; do not ask for a new deployment. Only when no
live run holds or is executing the stage does the refusal give the steering
handoff and a concrete create command. Ask steering or the release driver to
select the Stage-capable flow and create a Stage run that enrolls the item;
run creation remains the driver's responsibility:

```text
yoke deployment-runs create P FLOW --environment stage --idempotency-key KEY
```

The driver confirms enrollment and drives the run to `item-qa`. The holder
reads partitions, adding `--plan PLAN` to select an attached plan. Run
command-only cases and [launch free walks](walking.md#launch-a-walker).
A finished run cannot execute QA again; arrange a new qualifying run before
retrying.

A dependency-cleared notice cannot retarget an old frozen run. If the correction
is absent from that run's lineage, have the driver arrange a later candidate
that contains it and use that run's scoped command. The corrected member stays
in the old run until that release takes it over and carries the member and its
QA executions; never remove it to let the old run finish. An unknown
containment result is still a blocker. Never refresh a pin, edit an
endpoint or override a checkout to turn old evidence into proof of new code.
For unchanged code after setup repair or case correction, use the original
qualifying target and the appropriate scoped rerun or replacement command.

## Steering and surfaces without automatic wake

Confirm the diagnosis, correction ownership and milestone; staff the correction
and arrange qualifying delivery. Preserve the original owner's claim. Inspect
failed, deferred or unaddressed failure/dependency/stage notices and the current
member QA status; inspect notice delivery rather than assuming the worker ran.

Read the owner's actual harness manifest's `session_control` and `agent_wake`
capabilities. Queued means stored for delivery, injected means placed in its
receiving context, and acknowledged means receipt was recorded; none alone
proves the session resumed, inspected the target or ran QA. Verify new owner
activity and QA evidence. If its surface cannot wake automatically, arrange an
operator resume of that retained owner with the current scoped command and
checkpoint. Use supported session controls; never teach another harness's wake
primitive as a fallback.

If the owner is unavailable, follow the existing orphan/restaff rules: request
a checkpoint, reconcile/adopt stranded QA as required, and staff a successor
only after the former holder is legitimately released or terminated. Never
seize a live holder's claim. A dependency notice reports satisfaction; steering's
`GO ITEM` instruction authorizes activation after its activation blockers clear.
It is not a substitute for delivery evidence or authority to bypass other gates.
